import asyncio
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from inspect import signature
from pathlib import Path
from tempfile import gettempdir
from threading import Event
from typing import Concatenate
from urllib.parse import urlsplit
from urllib.request import url2pathname

from fastmcp import Client, FastMCP
from mcp.types import Tool
from pydantic import JsonValue, TypeAdapter
from sqlalchemy import Connection, Engine, event, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.opening import create_database
from agent_skills_mcp.atlas.deps import ReadingEngine
from agent_skills_mcp.atlas.models.inventory import Survey
from agent_skills_mcp.atlas.server import build_atlas_server
from agent_skills_mcp.atlas.settings import (
    DatabaseSettings,
    RangeSearchSettings,
    SearchSettings,
    get_variable_name,
    load_settings,
)
from agent_skills_mcp.atlas.tools.inventory import list_inventory
from agent_skills_mcp.models.settings import AtlasSettings
from agent_skills_mcp.plain_errors import PlainErrors
from tests.replies import join_text


def run_tool[**P, R](database: Path, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    settings = load_settings(RangeSearchSettings, database=database)
    parameters = signature(function).parameters
    begin = "BEGIN" if parameters["engine"].default is ReadingEngine else "BEGIN IMMEDIATE"
    kwargs.setdefault("engine", settings.get_engine().execution_options(begin=begin))
    if "settings" in parameters:
        kwargs.setdefault("settings", settings)
    return function(*args, **kwargs)


def read_environment_settings() -> RangeSearchSettings:
    fields = [name.removeprefix("atlas_") for name in AtlasSettings.model_fields]
    chosen = {field: os.environ[name] for field in fields if (name := get_variable_name(field)) in os.environ}
    return load_settings(RangeSearchSettings, **chosen)


def build_environment_server() -> FastMCP:
    server = build_atlas_server(read_environment_settings, Path(gettempdir()) / "data-atlas")
    server.add_middleware(PlainErrors())
    return server


def limit_candidates(limit: int) -> SearchSettings:
    return load_settings(SearchSettings).model_copy(update={"candidate_limit": limit})


def set_base(connection: Connection, base: str) -> None:
    connection.execute(update(orm.Setting).where(orm.Setting.name == "base").values(value=base))


def open_store(database: Path, base: str | None = None) -> Engine:
    settings = DatabaseSettings(database=database)
    database.parent.mkdir(parents=True, exist_ok=True)
    created = create_database(settings.database, settings.busy_timeout_seconds, settings.write_ahead_retry_seconds)
    engine = settings.get_engine()
    if created and base is not None:
        call_store(engine, set_base, base)
    return engine


def survey_location(database: Path, location: str) -> Survey:
    open_store(database)
    return run_tool(database, list_inventory, location)


def find_database(store: Engine) -> Path:
    return Path(url2pathname(urlsplit(str(store.url.database)).path))


def call_store[**P, R](
    store: Engine, function: Callable[Concatenate[Connection, P], R], *args: P.args, **kwargs: P.kwargs
) -> R:
    with store.begin() as connection:
        return function(connection, *args, **kwargs)


def run_export(variables: Mapping[str, str], arguments: Sequence[str] = ()) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "agent_skills_mcp.atlas.export.command", *arguments],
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
        async with Client(build_environment_server()) as client:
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
