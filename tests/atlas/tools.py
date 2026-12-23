from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from inspect import signature
from pathlib import Path
from typing import Concatenate

from fastmcp import FastMCP
from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.db import get_atlas_engine
from agent_skills_mcp.atlas.deps import ReadingEngine, get_reading_engine, get_writing_engine
from agent_skills_mcp.atlas.mcp import build_atlas_server
from agent_skills_mcp.atlas.preparing import prepare_database
from agent_skills_mcp.atlas.settings import DatabaseSettings, RangeSearchSettings, SearchSettings, load_settings


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def run_tool[**P, R](database: Path, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    settings = load_settings(RangeSearchSettings, database=database)
    kwargs.setdefault("settings", settings)
    get_engine = (
        get_reading_engine if signature(function).parameters["engine"].default is ReadingEngine else get_writing_engine
    )
    kwargs.setdefault("engine", get_engine(settings))
    kwargs.setdefault("read_time", partial(datetime.now, UTC))
    return function(*args, **kwargs)


def build_environment_server() -> FastMCP:
    return build_atlas_server(partial(load_settings, RangeSearchSettings), partial(datetime.now, UTC))


def limit_candidates(limit: int) -> SearchSettings:
    return load_settings(SearchSettings).model_copy(update={"candidate_limit": limit})


def open_store(database: Path, base: str | None = None) -> Engine:
    settings = DatabaseSettings(database=database)
    engine = get_atlas_engine(settings)
    prepare_database(engine, settings, partial(datetime.now, UTC), base)
    return engine


def find_database(store: Engine) -> Path:
    return Path(str(store.url.database))


def call_store[**P, R](
    store: Engine, function: Callable[Concatenate[Connection, P], R], *args: P.args, **kwargs: P.kwargs
) -> R:
    with store.begin() as connection:
        return function(connection, *args, **kwargs)
