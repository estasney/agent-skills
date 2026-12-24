from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Column, Connection, Engine, MetaData, Table, Text, func, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.engine import build_engine, execute_each
from agent_skills_mcp.atlas.entities import merges, names
from agent_skills_mcp.atlas.models.changes import Agent, Created, build_server_agent, build_worker_agent
from agent_skills_mcp.atlas.models.extraction import Stage
from agent_skills_mcp.atlas.models.inventory import Kind, State

from .tools import call_store, open_store


def create_store(folder: Path) -> Engine:
    return open_store(folder / "atlas.sqlite3", base="urn:test:")


def ensure_finished_file(connection: Connection) -> None:
    """Store a finished file whose ids are all 0, so that the server gives the ids that it gives without the file."""
    if connection.scalar(select(orm.Entity.id).where(orm.Entity.id == 0)) is not None:
        return
    terms = {"label": "/finished", "description": "a finished file"}
    connection.execute(
        insert(orm.Entity).values(id=0, **terms, label_key=terms["label"], description_key=terms["description"])
    )
    names.store_names(connection, [(0, terms["label"])])
    connection.execute(insert(orm.Version).values(id=0, file=0, hash="finished", is_text=False))
    connection.execute(
        insert(orm.File).values(entity=0, path="/finished", kind=Kind.FILE, version=0, state=State.UNLISTED)
    )
    connection.execute(insert(orm.Chunk).values(id=0, version=0, start=0, stop=1, stage=Stage.DONE))
    connection.execute(insert(orm.Lease).values(id=0, chunk=0, held_until=0))


def insert_items(connection: Connection, entities: Sequence[int]) -> None:
    ensure_finished_file(connection)
    lowest = connection.scalar(select(func.min(orm.Item.id)))
    first = 0 if lowest is None else min(lowest, 1) - 1
    execute_each(
        connection,
        insert(orm.Item),
        [
            {
                "id": first - index,
                "chunk": 0,
                "lease": 0,
                "name": f"item of {entity}",
                "committed": True,
                "entity": entity,
                "decided_in": 0,
            }
            for index, entity in enumerate(entities)
        ],
    )


def insert_entities(
    connection: Connection, agent: Agent, entities: Sequence[tuple[str, str, Sequence[str]]]
) -> list[int]:
    now = datetime.now(UTC)
    terms = [Created(label=label, description=description) for label, description, _ in entities]
    made = names.create_entities(connection, agent, terms, now)
    names.add_names(
        connection, agent, {made[each]: aliases for each, (*_, aliases) in zip(terms, entities, strict=True)}, now
    )
    return [made[each] for each in terms]


def insert_matched_entities(connection: Connection, entities: Sequence[tuple[str, str, Sequence[str]]]) -> list[int]:
    made = insert_entities(connection, build_server_agent(), entities)
    insert_items(connection, made)
    return made


def create_named_entities(store: Engine, entities: Sequence[tuple[str, str, Sequence[str]]]) -> list[int]:
    """Create entities that are matched to an item each, so that a search can return them."""
    return call_store(store, insert_matched_entities, entities)


def create_entity(store: Engine, label: str, description: str, aliases: Sequence[str]) -> int:
    [entity] = create_named_entities(store, [(label, description, aliases)])
    return entity


def create_entities(store: Engine, terms: Sequence[tuple[str, str]]) -> list[int]:
    return create_named_entities(store, [(label, description, []) for label, description in terms])


def create_loose_entity(store: Engine, label: str, description: str) -> int:
    """Create an entity that no item is matched to, as a later decision leaves one."""
    [entity] = call_store(store, insert_entities, build_server_agent(), [(label, description, [])])
    return entity


def write_merge(store: Engine, entities: Sequence[int]) -> int:
    return call_store(store, merges.merge_entities, build_worker_agent(), entities, datetime.now(UTC))


def end_leases(database: Path) -> None:
    with open_store(database).begin() as connection:
        connection.execute(update(orm.Lease).values(held_until=0))


def create_foreign_table(database: Path, name: str) -> None:
    Table(name, MetaData(), Column("body", Text)).create(build_engine(database, "rwc", 60))
