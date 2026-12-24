import asyncio
import os
import subprocess
import sys
from collections.abc import Callable, Mapping
from functools import cache
from inspect import signature
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import Concatenate

from fastmcp import Client, FastMCP
from mcp.types import Tool
from pydantic import JsonValue, TypeAdapter
from sqlalchemy import Connection, Engine, event, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.models.inventory import Survey
from agent_skills_mcp.atlas.server import build_atlas_server
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.inventory import list_inventory
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.plain_errors import PlainErrors
from tests.replies import join_text


def build_settings(database: Path, **chosen: object) -> Settings:
    user = UserSettings()
    return Settings.model_validate(
        {
            "database": database,
            "range_max": user.atlas_range_max,
            "lease_seconds": user.atlas_lease_seconds,
            "trigram_threshold": user.atlas_trigram_threshold,
            **chosen,
        }
    )


def read_chosen_settings() -> dict[str, str]:
    """Read the settings other than the database that a test chose with DATA_ATLAS_ variables."""
    prefix = "DATA_ATLAS_"
    return {
        name.removeprefix(prefix).lower(): value
        for name, value in os.environ.items()
        if name.startswith(prefix) and name != "DATA_ATLAS_DATABASE"
    }


def read_environment_settings() -> Settings:
    return build_settings(Path(os.environ["DATA_ATLAS_DATABASE"]), **read_chosen_settings())


def build_environment_server() -> FastMCP:
    server = build_atlas_server(read_environment_settings())
    server.add_middleware(PlainErrors())
    return server


def limit_candidates(limit: int) -> Settings:
    return build_settings(Path("data-atlas.sqlite3"), **{**read_chosen_settings(), "candidate_limit": limit})


@cache
def open_engine(database: Path) -> Engine:
    database.parent.mkdir(parents=True, exist_ok=True)
    return build_settings(database).engine


def set_base(connection: Connection, base: str) -> None:
    connection.execute(update(orm.Setting).where(orm.Setting.name == "base").values(value=base))


def open_store(database: Path, base: str | None = None) -> Engine:
    engine = open_engine(database.resolve())
    if base is not None:
        call_store(engine, set_base, base)
    return engine


def run_tool[**P, R](database: Path, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    kwargs.setdefault("engine", open_store(database))
    if "settings" in signature(function).parameters:
        kwargs.setdefault("settings", build_settings(database.resolve(), **read_chosen_settings()))
    return function(*args, **kwargs)


def survey_location(database: Path, location: str) -> Survey:
    return run_tool(database, list_inventory, location)


def find_database(store: Engine) -> Path:
    return Path(str(store.url.database))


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


def call_tool(name: str, arguments: dict[str, JsonValue]) -> tuple[bool, JsonValue, str]:
    async def run() -> tuple[bool, JsonValue, str]:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool(name, arguments, raise_on_error=False)
            said = join_text(result.content)
            return result.is_error, result.structured_content, said

    return asyncio.run(run())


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


def watch_write_lock(engine: Engine) -> Event:
    asked = Event()

    def notice(_connection: Connection, _cursor: object, statement: str, *_rest: object) -> None:
        if statement == "BEGIN IMMEDIATE":
            asked.set()

    event.listen(engine, "before_cursor_execute", notice)
    return asked
