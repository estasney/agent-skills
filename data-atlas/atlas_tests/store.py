import sqlite3
from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path

from rdflib import Graph

from data_atlas.commands import opened
from data_atlas.editing import Edits
from data_atlas.log import Reference
from data_atlas.merging import Merge
from data_atlas.records import Agent, Change, EntityId, Statement, Value
from data_atlas.search import Candidate, Hit
from data_atlas.settings import DatabaseSettings, SearchSettings

from . import reads


class Store:
    def __init__(self, settings: DatabaseSettings, base: str | None = None) -> None:
        self.atlas = opened(settings, base)

    @property
    def path(self) -> Path:
        return self.atlas.database.path

    @property
    def connection(self) -> sqlite3.Connection:
        return self.atlas.database.connection

    @property
    def base(self) -> str:
        return self.atlas.database.base

    def close(self) -> None:
        self.atlas.database.close()

    def transaction(self) -> AbstractContextManager[None]:
        return self.atlas.database.transaction()

    def write(self, agent: Agent, edits: Sequence[Edits | Merge]) -> list[EntityId]:
        return reads.write_edits(self.atlas, agent, edits)

    def apply(self, agent: Agent, edits: Sequence[Edits | Merge]) -> list[EntityId]:
        return reads.apply_edits(self.atlas, agent, edits)

    def rebuild(self) -> None:
        reads.rebuild(self.atlas)

    def reference(self, agent: Agent, material: str) -> str:
        return self.atlas.log.reference(agent, material)

    def references(self) -> list[Reference]:
        return self.atlas.log.references()

    def log(self) -> list[Change]:
        return self.atlas.log.log()

    def entities(self) -> list[EntityId]:
        return self.atlas.log.entities()

    def label(self, entity: str) -> str | None:
        return self.atlas.terms.label(entity)

    def description(self, entity: str) -> str | None:
        return self.atlas.terms.description(entity)

    def aliases(self, entity: str) -> list[str]:
        return self.atlas.terms.aliases(entity)

    def redirect(self, entity: str) -> EntityId | None:
        return self.atlas.terms.redirect(entity)

    def statements(self, entity: str) -> list[Statement]:
        return self.atlas.statements.statements(entity)

    def removed(self, entity: str) -> bool:
        return self.atlas.entities.removed(entity)

    def inventoried_at(self, entity: str) -> EntityId | None:
        return self.atlas.places.inventoried_at(entity)

    def with_value(self, prop: str, value: Value) -> list[EntityId]:
        return self.atlas.statements.with_value(prop, value)

    def candidates(self, name: str, settings: SearchSettings) -> list[Candidate]:
        return self.atlas.search.candidates(name, settings)

    def search(self, name: str, settings: SearchSettings) -> list[Hit]:
        return self.atlas.search.search(name, settings)

    def similar(self, key: str, threshold: float) -> list[tuple[str | int | None, ...]]:
        return self.atlas.search.similar(key, threshold)

    def entity(self, entity: str) -> reads.Entity:
        return reads.read_entity(self.atlas, entity)

    def history(self, entity: str) -> list[reads.Step]:
        return reads.read_history(self.atlas, entity)

    def scoped(self, entity: str) -> list[reads.Scoped]:
        return reads.read_scopes(self.atlas, entity)

    def inside(self, entity: str) -> list[EntityId]:
        return reads.list_inside(self.atlas, entity)


def source_of(store: Store, root: Path) -> EntityId | None:
    return store.atlas.places.source_of(root)


def exported(store: Store) -> Graph:
    return store.atlas.exporter.exported()
