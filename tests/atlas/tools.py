from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from fastmcp import FastMCP

from agent_skills_mcp.atlas.atlas import Atlas
from agent_skills_mcp.atlas.mcp import AtlasTools, build_atlas_server
from agent_skills_mcp.atlas.opening import open_atlas
from agent_skills_mcp.atlas.settings import DatabaseSettings, RangeSearchSettings, SearchSettings, load_settings


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def build_tools(database: Path, read_time: Callable[[], datetime] | None = None) -> AtlasTools:
    return AtlasTools(
        partial(load_settings, RangeSearchSettings, database=database), read_time or partial(datetime.now, UTC)
    )


def build_environment_server() -> FastMCP:
    return build_atlas_server(partial(load_settings, RangeSearchSettings), partial(datetime.now, UTC))


def limit_candidates(limit: int) -> SearchSettings:
    return load_settings(SearchSettings).model_copy(update={"candidate_limit": limit})


def open_store(database: Path, base: str | None = None) -> Atlas:
    return open_atlas(DatabaseSettings(database=database), partial(datetime.now, UTC), base)
