import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from functools import partial
from inspect import signature
from pathlib import Path
from tempfile import gettempdir
from typing import Concatenate
from urllib.parse import urlsplit
from urllib.request import url2pathname

import time_machine
from fastmcp import FastMCP
from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.deps import ReadingEngine
from agent_skills_mcp.atlas.mcp import build_atlas_server, list_inventory
from agent_skills_mcp.atlas.opening import create_database
from agent_skills_mcp.atlas.setting_store import save_setting
from agent_skills_mcp.atlas.settings import DatabaseSettings, RangeSearchSettings, SearchSettings, load_settings
from agent_skills_mcp.atlas.surveying import Survey


class Clock:
    def __init__(self, traveller: time_machine.Traveller, now: datetime) -> None:
        self.traveller = traveller
        self.moment = now

    @property
    def now(self) -> datetime:
        return self.moment

    @now.setter
    def now(self, moment: datetime) -> None:
        self.moment = moment
        self.traveller.move_to(moment, tick=False)


def run_tool[**P, R](database: Path, function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    settings = load_settings(RangeSearchSettings, database=database)
    parameters = signature(function).parameters
    begin = "BEGIN" if parameters["engine"].default is ReadingEngine else "BEGIN IMMEDIATE"
    kwargs.setdefault("engine", settings.get_engine().execution_options(begin=begin))
    if "settings" in parameters:
        kwargs.setdefault("settings", settings)
    return function(*args, **kwargs)


def build_environment_server() -> FastMCP:
    return build_atlas_server(partial(load_settings, RangeSearchSettings), Path(gettempdir()) / "data-atlas")


def limit_candidates(limit: int) -> SearchSettings:
    return load_settings(SearchSettings).model_copy(update={"candidate_limit": limit})


def open_store(database: Path, base: str | None = None) -> Engine:
    settings = DatabaseSettings(database=database)
    database.parent.mkdir(parents=True, exist_ok=True)
    created = create_database(settings.database, settings.busy_timeout_seconds, settings.write_ahead_retry_seconds)
    engine = settings.get_engine()
    if created and base is not None:
        call_store(engine, save_setting, "base", base)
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
        [sys.executable, "-m", "agent_skills_mcp.atlas.export_command", *arguments],
        capture_output=True,
        check=False,
        env={**os.environ, **variables},
    )
