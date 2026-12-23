from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Column, Connection, Engine, MetaData, Table, Text, delete

from agent_skills_mcp.atlas import drafting, ids, orm
from agent_skills_mcp.atlas.db import build_engine
from agent_skills_mcp.atlas.editing import Create, Edits
from agent_skills_mcp.atlas.log import apply_changes
from agent_skills_mcp.atlas.merging import merge_targets
from agent_skills_mcp.atlas.records import Agent, EntityId

from .reads import select_changes
from .tools import call_store, open_store


def build_person() -> Agent:
    return Agent(kind="Person", name="tester")


def create_store(folder: Path) -> Engine:
    return open_store(folder / "atlas.sqlite3", base="urn:test:")


def apply_edits(connection: Connection, agent: Agent, edits: Sequence[Edits]) -> list[EntityId]:
    return drafting.apply_edits(connection, agent, edits, datetime.now(UTC))


def ensure_reference(connection: Connection, agent: Agent, material: str) -> str:
    return ids.ensure_references(connection, agent, [material])[material]


def write_edits(store: Engine, agent: Agent, edits: Sequence[Edits]) -> list[EntityId]:
    return call_store(store, apply_edits, agent, edits)


def write_merge(store: Engine, agent: Agent, entities: frozenset[EntityId]) -> EntityId:
    return call_store(store, merge_targets, agent, entities, datetime.now(UTC))


def create_entity(store: Engine, agent: Agent, label: str, description: str, aliases: list[str]) -> EntityId:
    [entity] = write_edits(store, agent, [Create(label=label, description=description, aliases=aliases)])
    return entity


def create_entities(store: Engine, agent: Agent, terms: list[tuple[str, str]]) -> list[EntityId]:
    return write_edits(store, agent, [Create(label=label, description=description) for label, description in terms])


def create_foreign_table(database: Path, name: str) -> None:
    Table(name, MetaData(), Column("body", Text)).create(build_engine(database, "rwc", 60))


def rebuild_derived_tables(connection: Connection) -> None:
    for table in (
        orm.CurrentReference,
        orm.Current,
        orm.History,
        orm.Label,
        orm.LabelHistory,
        orm.Description,
        orm.DescriptionHistory,
        orm.Alias,
        orm.Redirect,
        orm.EntityMention,
        orm.Term,
        orm.TermName,
        orm.TermWords,
        orm.TermGrams,
        orm.TrigramName,
        orm.Trigram,
    ):
        connection.execute(delete(table))
    apply_changes(connection, select_changes(connection))


def rebuild(store: Engine) -> None:
    call_store(store, rebuild_derived_tables)
