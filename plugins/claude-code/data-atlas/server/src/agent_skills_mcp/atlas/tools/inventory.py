from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from pydantic import Field
from sqlalchemy import Engine

from agent_skills_mcp.atlas.deps import CallSettings, WritingEngine
from agent_skills_mcp.atlas.inventory.listing import resolve_location
from agent_skills_mcp.atlas.inventory.survey import survey_location
from agent_skills_mcp.atlas.inventory.tags import tag_files
from agent_skills_mcp.atlas.models.changes import build_server_agent, build_worker_agent
from agent_skills_mcp.atlas.models.inventory import Checked, Survey, Tag
from agent_skills_mcp.atlas.settings import RangeSearchSettings


def list_inventory(
    location: Annotated[str, Field(description="the path of an existing folder or file")],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Survey:
    """
    Add the files at a location to the inventory.
    The reply lists the entries that have no reason yet.
    Call it again to pick up new and changed files.
    A changed file gets new ranges to mark and its old mentions stay.
    A file that is gone or ignored keeps its records and is no longer listed.
    The reply names in `unopened` each path that this server cannot open.
    Open the path or put it in `.gitignore`, then call it again.
    Until then `tag_inventory` names the path too.
    """
    root = resolve_location(Path(location))
    with engine.begin() as connection:
        return survey_location(connection, build_server_agent(), settings, root, datetime.now(UTC))


def tag_inventory(
    location: Annotated[str, Field(description="a location that list_inventory has surveyed")],
    tags: Annotated[list[Tag], Field(description="one tag per entry")],
    engine: Engine = WritingEngine,
) -> Checked:
    """
    Give inventory entries their reasons.
    `done` is true when no entry is left without a reason.
    Until then the reply lists the entries that still need a reason.
    The reply names in `unopened` the paths that the last survey of this location could not open.
    They stay until the next survey of this location.
    Open them or put them in `.gitignore`, then call `list_inventory` again.
    """
    root = resolve_location(Path(location))
    with engine.begin() as connection:
        return tag_files(connection, build_worker_agent(), root, tags, datetime.now(UTC))
