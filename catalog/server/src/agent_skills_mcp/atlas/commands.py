from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from agent_skills_mcp.atlas.atlas import Atlas, build_atlas
from agent_skills_mcp.atlas.chunks import RangeId
from agent_skills_mcp.atlas.committing import Committed
from agent_skills_mcp.atlas.correcting import NothingToEdit
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.database import Database, ForeignDatabase, NoDatabase
from agent_skills_mcp.atlas.decisions import Decided, Decision, Resolved
from agent_skills_mcp.atlas.inventory import Row
from agent_skills_mcp.atlas.leasing import Leased
from agent_skills_mcp.atlas.listing import list_entries, resolve_location
from agent_skills_mcp.atlas.lookup import Found, Mentioned, collect_mentions
from agent_skills_mcp.atlas.marking import Item
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.records import EntityId, ItemId
from agent_skills_mcp.atlas.search import Hit
from agent_skills_mcp.atlas.settings import (
    DatabaseSettings,
    RangeSearchSettings,
    StoredRangeSettings,
    StoredSearchSettings,
)
from agent_skills_mcp.atlas.tagging import Checked, Tag
from agent_skills_mcp.atlas.upgrading import claim_database, prepare_ranges


def open_atlas(settings: DatabaseSettings, base: str | None = None) -> Atlas:
    atlas = build_atlas(Database(settings))
    try:
        with atlas.database.open_transaction():
            claim_database(atlas, base)
    except ForeignDatabase:
        atlas.database.close()
        raise
    return atlas


def open_existing_atlas(settings: DatabaseSettings) -> Atlas:
    if not settings.database.is_file():
        raise NoDatabase(settings.database)
    return open_atlas(settings)


@contextmanager
def read_atlas(atlas: Atlas) -> Generator[Atlas]:
    try:
        yield atlas
    finally:
        atlas.database.close()


@contextmanager
def write_atlas(atlas: Atlas) -> Generator[Atlas]:
    with read_atlas(atlas), atlas.database.open_transaction():
        yield atlas


@contextmanager
def write_ranges(settings: DatabaseSettings) -> Generator[Atlas]:
    with write_atlas(open_existing_atlas(settings)) as atlas:
        prepare_ranges(atlas)
        yield atlas


def survey(settings: DatabaseSettings, location: Path) -> list[Row]:
    root = resolve_location(location)
    if not settings.database.exists():
        list_entries(root, settings.database)
    with write_atlas(open_atlas(settings)) as atlas:
        return atlas.surveyor.survey(root, settings.database)


def tag(settings: DatabaseSettings, location: Path, tags: list[Tag]) -> Checked:
    root = resolve_location(location)
    with write_atlas(open_atlas(settings)) as atlas:
        return atlas.tagger.tag(root, tags)


def lease_range(settings: RangeSearchSettings) -> Leased:
    with write_ranges(settings) as atlas:
        return atlas.leaser.lease_range(settings)


def mark(settings: RangeSearchSettings, leased: RangeId, directives: list[str]) -> list[Item]:
    with write_ranges(settings) as atlas:
        return atlas.marker.mark(settings, leased, directives)


def commit(settings: StoredRangeSettings, leased: RangeId) -> Committed:
    with write_ranges(settings) as atlas:
        return atlas.committer.commit(settings, leased)


def resolve(settings: StoredRangeSettings, leased: RangeId, decisions: list[Decision]) -> Resolved:
    with write_ranges(settings) as atlas:
        return atlas.decider.resolve(settings, leased, decisions)


def revise(settings: DatabaseSettings, decisions: list[Decision]) -> list[Decided]:
    with write_ranges(settings) as atlas:
        return atlas.decider.revise(decisions)


def count_ranges(settings: StoredRangeSettings) -> Counts:
    with write_ranges(settings) as atlas:
        return atlas.counter.count_ranges(settings)


def read_entities(settings: DatabaseSettings, entities: list[EntityId]) -> list[Found]:
    with read_atlas(open_existing_atlas(settings)) as atlas:
        return [atlas.lookup.read_entity(entity) for entity in entities]


def search(settings: StoredSearchSettings, name: str) -> list[Hit]:
    with read_atlas(open_existing_atlas(settings)) as atlas:
        return atlas.search.search(name, settings)


def find_mentions(settings: DatabaseSettings, entities: list[EntityId]) -> list[Mentioned]:
    with write_ranges(settings) as atlas:
        found = [atlas.lookup.find_mentions(entity) for entity in dict.fromkeys(entities)]
    return collect_mentions(found)


def merge(settings: DatabaseSettings, entities: list[ItemId]) -> Found:
    with write_atlas(open_existing_atlas(settings)) as atlas:
        return atlas.lookup.read_entity(atlas.merger.merge_all(entities))


def edit(
    settings: DatabaseSettings,
    entity: ItemId,
    label: Text | None = None,
    description: Text | None = None,
    aliases: list[Text] | None = None,
) -> Found:
    if label is None and description is None and not aliases:
        raise NothingToEdit
    with write_atlas(open_existing_atlas(settings)) as atlas:
        atlas.corrector.edit(entity, label, description, aliases)
        return atlas.lookup.read_entity(entity)
