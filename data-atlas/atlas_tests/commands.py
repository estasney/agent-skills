from pathlib import Path

from data_atlas import entities, inventory, ranges, store
from data_atlas.settings import (
    DatabaseSettings,
    RangeSearchSettings,
    RangeSettings,
    SearchSettings,
    StoredRangeSettings,
    StoredSearchSettings,
    load_settings,
)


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


def open_store(database: Path, base: str | None = None) -> store.Store:
    return store.Store(locate_database(database), base)


def survey(database: Path, location: Path) -> list[inventory.Row]:
    return inventory.survey(locate_database(database), location)


def tag(database: Path, location: Path, tags: list[inventory.Tag]) -> inventory.Checked:
    return inventory.tag(locate_database(database), location, tags)


def read_inventory(database: Path, location: Path) -> list[inventory.Row]:
    return inventory.inventory(locate_database(database), location)


def find_entities(database: Path, ids: list[str]) -> list[entities.Found]:
    return entities.lookup(locate_database(database), ids)


def find_mentions(database: Path, ids: list[str]) -> list[entities.Mentioned]:
    return entities.mentions(locate_database(database), ids)


def merge(database: Path, ids: list[str]) -> entities.Found:
    return entities.merge(locate_database(database), ids)


def edit(
    database: Path,
    entity: str,
    label: str | None = None,
    description: str | None = None,
    aliases: list[str] | None = None,
) -> entities.Found:
    return entities.edit(locate_database(database), entity, label, description, aliases)


def find_candidates(database: Path, name: str) -> list[store.Candidate]:
    return entities.candidates(choose_search(database), name)


def search(database: Path, name: str) -> list[store.Hit]:
    return entities.search(choose_search(database), name)


def lease_range(database: Path) -> ranges.Leased:
    return ranges.lease_range(choose_range_search(database))


def mark(database: Path, leased: str, directives: list[str]) -> list[ranges.Item]:
    return ranges.mark(choose_range_search(database), leased, directives)


def commit(database: Path, leased: str) -> ranges.Committed:
    return ranges.commit(choose_ranges(database), leased)


def resolve(database: Path, leased: str, decisions: list[ranges.Decision]) -> ranges.Resolved:
    return ranges.resolve(choose_ranges(database), leased, decisions)


def revise(database: Path, decisions: list[ranges.Decision]) -> list[ranges.Decided]:
    return ranges.revise(locate_database(database), decisions)


def count_ranges(database: Path) -> ranges.Counts:
    return ranges.status(choose_ranges(database))


def list_items(database: Path) -> list[ranges.Kept]:
    return ranges.items(locate_database(database))
