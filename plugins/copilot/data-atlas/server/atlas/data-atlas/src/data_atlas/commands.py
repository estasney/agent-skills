from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from data_atlas.atlas import Atlas, build_atlas
from data_atlas.chunks import RangeId
from data_atlas.committing import Committed
from data_atlas.correcting import NothingToEdit
from data_atlas.counting import Counts
from data_atlas.database import Database, ForeignDatabase, NoDatabase
from data_atlas.decisions import Decided, Decision, Resolved
from data_atlas.inventory import Row
from data_atlas.leasing import Leased
from data_atlas.listing import entries, resolved
from data_atlas.lookup import Found, Mentioned, check_lines
from data_atlas.marking import Item
from data_atlas.names import Text
from data_atlas.records import EntityId, ItemId
from data_atlas.search import Hit
from data_atlas.settings import DatabaseSettings, RangeSearchSettings, StoredRangeSettings, StoredSearchSettings
from data_atlas.tagging import Checked, Tag
from data_atlas.upgrading import claim, prepare_ranges


def opened(settings: DatabaseSettings, base: str | None = None) -> Atlas:
    atlas = build_atlas(Database(settings))
    try:
        with atlas.database.transaction():
            claim(atlas, base)
    except ForeignDatabase:
        atlas.database.close()
        raise
    return atlas


def existing(settings: DatabaseSettings) -> Atlas:
    if not settings.database.is_file():
        raise NoDatabase(settings.database)
    return opened(settings)


@contextmanager
def read_atlas(atlas: Atlas) -> Generator[Atlas]:
    try:
        yield atlas
    finally:
        atlas.database.close()


@contextmanager
def write_atlas(atlas: Atlas) -> Generator[Atlas]:
    with read_atlas(atlas), atlas.database.transaction():
        yield atlas


@contextmanager
def write_ranges(settings: DatabaseSettings) -> Generator[Atlas]:
    with write_atlas(existing(settings)) as atlas:
        prepare_ranges(atlas)
        yield atlas


def survey(settings: DatabaseSettings, location: Path) -> list[Row]:
    root = resolved(location)
    if not settings.database.exists():
        entries(root, settings.database)
    with write_atlas(opened(settings)) as atlas:
        return atlas.surveyor.survey(root, settings.database)


def tag(settings: DatabaseSettings, location: Path, tags: list[Tag]) -> Checked:
    root = resolved(location)
    with write_atlas(opened(settings)) as atlas:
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


def status(settings: StoredRangeSettings) -> Counts:
    with write_ranges(settings) as atlas:
        return atlas.counter.status(settings)


def lookup(settings: DatabaseSettings, entities: list[EntityId]) -> list[Found]:
    with read_atlas(existing(settings)) as atlas:
        return [atlas.lookup.found(entity) for entity in entities]


def search(settings: StoredSearchSettings, name: str) -> list[Hit]:
    with read_atlas(existing(settings)) as atlas:
        return atlas.search.search(name, settings)


def mentions(settings: DatabaseSettings, entities: list[EntityId]) -> list[Mentioned]:
    with write_ranges(settings) as atlas:
        found = [atlas.lookup.where(entity) for entity in dict.fromkeys(entities)]
    return check_lines(found)


def merge(settings: DatabaseSettings, entities: list[ItemId]) -> Found:
    with write_atlas(existing(settings)) as atlas:
        return atlas.lookup.found(atlas.merger.merge_all(entities))


def edit(
    settings: DatabaseSettings,
    entity: ItemId,
    label: Text | None = None,
    description: Text | None = None,
    aliases: list[Text] | None = None,
) -> Found:
    if label is None and description is None and not aliases:
        raise NothingToEdit
    with write_atlas(existing(settings)) as atlas:
        atlas.corrector.edit(entity, label, description, aliases)
        return atlas.lookup.found(entity)
