import asyncio
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from inspect import signature
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Concatenate

from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from mcp.types import TextContent, Tool
from pydantic import JsonValue, TypeAdapter
from sqlalchemy import Connection, Engine, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.models.inventory import Survey
from agent_skills_mcp.atlas.server import build_atlas_server
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.inventory import list_inventory
from agent_skills_mcp.models.settings import UserSettings

type Reply = tuple[bool, JsonValue, str]


def build_settings(database: Path, **chosen: object) -> Settings:
    user = UserSettings()
    database.parent.mkdir(parents=True, exist_ok=True)
    return Settings.model_validate(
        {
            "database": database,
            "range_max": user.atlas_range_max,
            "lease_seconds": user.atlas_lease_seconds,
            "trigram_threshold": user.atlas_trigram_threshold,
            **chosen,
        }
    )


def create_database(database: Path) -> Settings:
    settings = build_settings(database)
    settings.get_engine().dispose()
    return settings


def limit_candidates(limit: int, **chosen: object) -> Settings:
    return build_settings(Path("data-atlas.sqlite3"), candidate_limit=limit, **chosen)


def set_base(connection: Connection, base: str) -> None:
    connection.execute(update(orm.Setting).where(orm.Setting.name == "base").values(value=base))


def run_tool[**P, R](settings: Settings, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    kwargs.setdefault("engine", settings.get_engine())
    if "settings" in signature(function).parameters:
        kwargs.setdefault("settings", settings)
    return function(*args, **kwargs)


def survey_location(settings: Settings, location: str) -> Survey:
    return run_tool(settings, list_inventory, location)


def call_store[**P, R](
    store: Engine, function: Callable[Concatenate[Connection, P], R], *args: P.args, **kwargs: P.kwargs
) -> R:
    with store.begin() as connection:
        return function(connection, *args, **kwargs)


def run_export(database: Path, variables: Mapping[str, str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "agent_skills_mcp.atlas.export.command", str(database)],
        capture_output=True,
        check=False,
        env={**os.environ, **variables},
    )


async def send_call(client: Client[FastMCPTransport], name: str, arguments: dict[str, JsonValue]) -> Reply:
    result = await client.call_tool(name, arguments, raise_on_error=False)
    said = " ".join(block.text for block in result.content if isinstance(block, TextContent))
    return result.is_error, result.structured_content, said


async def send_accepted(client: Client[FastMCPTransport], name: str, arguments: dict[str, JsonValue]) -> JsonValue:
    failed, reply, said = await send_call(client, name, arguments)
    assert not failed, said
    return reply


def serve_together[R](
    settings: Settings, works: Sequence[Callable[[Client[FastMCPTransport]], Awaitable[R]]]
) -> list[R]:
    async def run() -> list[R]:
        async with Client(build_atlas_server(settings)) as client:
            return list(await asyncio.gather(*(work(client) for work in works)))

    return asyncio.run(run())


def call_tool(settings: Settings, name: str, arguments: dict[str, JsonValue]) -> Reply:
    [reply] = serve_together(settings, [partial(send_call, name=name, arguments=arguments)])
    return reply


def list_served_tools() -> dict[str, Tool]:
    async def list_tools() -> dict[str, Tool]:
        with TemporaryDirectory() as folder:
            async with Client(build_atlas_server(build_settings(Path(folder) / "atlas.sqlite3"))) as client:
                return {tool.name: tool for tool in await client.list_tools()}

    return asyncio.run(list_tools())


def read_parameter_text(tool: str, parameter: str) -> str:
    match TypeAdapter(JsonValue).validate_python(list_served_tools()[tool].input_schema):
        case {"properties": {**properties}}:
            match properties[parameter]:
                case {"description": str(text)}:
                    return text
                case _:
                    raise LookupError(f"{parameter} of {tool} has no text")
        case _:
            raise LookupError(f"{tool} has no parameters")
