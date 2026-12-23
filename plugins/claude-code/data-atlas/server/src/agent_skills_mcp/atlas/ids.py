from functools import cache

from sqlalchemy import Connection, Select, bindparam, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.sql.dml import ReturningInsert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.records import Agent, Closed, EntityId


class Reference(Closed):
    id: str
    agent: Agent
    material: str


class UnknownEntity(KeyError):
    def __init__(self, entity: str) -> None:
        super().__init__(entity)
        self.entity = entity


class UnknownReference(KeyError):
    def __init__(self, reference: str) -> None:
        super().__init__(reference)
        self.reference = reference


@cache
def build_counter_insert() -> ReturningInsert[int]:
    return (
        insert(orm.Counter)
        .on_conflict_do_update(index_elements=[orm.Counter.prefix], set_={"last": orm.Counter.last + 1})
        .returning(orm.Counter.last)
    )


def mint_id(connection: Connection, prefix: str) -> str:
    last = connection.scalars(build_counter_insert(), {"prefix": prefix, "last": 1}).one()
    return f"{prefix}{last}"


def add_entity(connection: Connection, prefix: str) -> EntityId:
    entity = mint_id(connection, prefix)
    connection.execute(insert(orm.Entity), {"id": entity})
    return entity


@cache
def build_entity_select() -> Select[str]:
    return select(orm.Entity.id).where(orm.Entity.id == bindparam("entity"))


def check_entity(connection: Connection, entity: str) -> None:
    if connection.scalar(build_entity_select(), {"entity": entity}) is None:
        raise UnknownEntity(entity)


def list_entities(connection: Connection) -> list[EntityId]:
    return list(
        connection.scalars(
            select(orm.Entity.id).order_by(func.substr(orm.Entity.id, 1, 1), build_number_order(orm.Entity.id))
        )
    )


def ensure_reference(connection: Connection, agent: Agent, material: str) -> str:
    match connection.scalar(
        select(orm.Reference.id).where(orm.Reference.agent == agent, orm.Reference.material == material)
    ):
        case None:
            made = mint_id(connection, "R")
            connection.execute(insert(orm.Reference), {"id": made, "agent": agent, "material": material})
            return made
        case found:
            return found


@cache
def build_reference_select() -> Select[str]:
    return select(orm.Reference.id).where(orm.Reference.id == bindparam("reference"))


def check_reference(connection: Connection, reference: str) -> None:
    if connection.scalar(build_reference_select(), {"reference": reference}) is None:
        raise UnknownReference(reference)


def list_references(connection: Connection) -> list[Reference]:
    return [
        Reference(id=found, agent=agent, material=material)
        for found, agent, material in connection.execute(
            select(orm.Reference.id, orm.Reference.agent, orm.Reference.material).order_by(
                build_number_order(orm.Reference.id)
            )
        )
    ]
