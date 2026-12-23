from pathlib import Path

from fastmcp import FastMCP

from agent_skills_mcp.atlas import commands
from agent_skills_mcp.atlas.atlas import Atlas
from agent_skills_mcp.atlas.committing import Committed
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.decisions import Decided, Decision, Resolved
from agent_skills_mcp.atlas.inventory import Row
from agent_skills_mcp.atlas.leasing import Leased
from agent_skills_mcp.atlas.lookup import Found, Mentioned
from agent_skills_mcp.atlas.marking import Item
from agent_skills_mcp.atlas.mcp import build_atlas_server
from agent_skills_mcp.atlas.search import Candidate, Hit
from agent_skills_mcp.atlas.settings import (
    DatabaseSettings,
    RangeSearchSettings,
    RangeSettings,
    SearchSettings,
    StoredRangeSettings,
    StoredSearchSettings,
    load_settings,
)
from agent_skills_mcp.atlas.tagging import Checked, Tag

from . import reads


def build_environment_server() -> FastMCP:
    return build_atlas_server(lambda: load_settings(RangeSearchSettings))


def limit_candidates(limit: int) -> SearchSettings:
    return load_settings(SearchSettings).model_copy(update={"candidate_limit": limit})


def locate_database(database: Path) -> DatabaseSettings:
    return DatabaseSettings(database=database)


def choose_ranges(database: Path) -> StoredRangeSettings:
    return StoredRangeSettings(database=database, **load_settings(RangeSettings).model_dump())


def choose_search(database: Path) -> StoredSearchSettings:
    return StoredSearchSettings(database=database, **load_settings(SearchSettings).model_dump())


def choose_range_search(database: Path) -> RangeSearchSettings:
    return RangeSearchSettings(
        database=database, **load_settings(RangeSettings).model_dump(), **load_settings(SearchSettings).model_dump()
    )


def open_store(database: Path, base: str | None = None) -> Atlas:
    return commands.open_atlas(locate_database(database), base)


def survey(database: Path, location: Path) -> list[Row]:
    return commands.survey(locate_database(database), location)


def tag(database: Path, location: Path, tags: list[Tag]) -> Checked:
    return commands.tag(locate_database(database), location, tags)


def read_inventory(database: Path, location: Path) -> list[Row]:
    return reads.read_inventory(locate_database(database), location)


def read_entities(database: Path, ids: list[str]) -> list[Found]:
    return commands.read_entities(locate_database(database), ids)


def find_mentions(database: Path, ids: list[str]) -> list[Mentioned]:
    return commands.find_mentions(locate_database(database), ids)


def merge(database: Path, ids: list[str]) -> Found:
    return commands.merge(locate_database(database), ids)


def edit(
    database: Path,
    entity: str,
    label: str | None = None,
    description: str | None = None,
    aliases: list[str] | None = None,
) -> Found:
    return commands.edit(locate_database(database), entity, label, description, aliases)


def find_candidates(database: Path, name: str) -> list[Candidate]:
    return reads.read_candidates(choose_search(database), name)


def search(database: Path, name: str) -> list[Hit]:
    return commands.search(choose_search(database), name)


def lease_range(database: Path) -> Leased:
    return commands.lease_range(choose_range_search(database))


def mark(database: Path, leased: str, directives: list[str]) -> list[Item]:
    return commands.mark(choose_range_search(database), leased, directives)


def commit(database: Path, leased: str) -> Committed:
    return commands.commit(choose_ranges(database), leased)


def resolve(database: Path, leased: str, decisions: list[Decision]) -> Resolved:
    return commands.resolve(choose_ranges(database), leased, decisions)


def revise(database: Path, decisions: list[Decision]) -> list[Decided]:
    return commands.revise(locate_database(database), decisions)


def count_ranges(database: Path) -> Counts:
    return commands.count_ranges(choose_ranges(database))


def list_items(database: Path) -> list[reads.Kept]:
    return reads.read_items(locate_database(database))
