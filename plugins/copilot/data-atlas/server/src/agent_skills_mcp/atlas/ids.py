from collections.abc import Collection, Sequence
from functools import cache

from sqlalchemy import Connection, Select, bindparam, func, select
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import Agent, Claim, Closed, EntityId, EntityValue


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


def take_id(counters: dict[str, int], prefix: str) -> str:
    counters[prefix] = counters.get(prefix, 0) + 1
    return f"{prefix}{counters[prefix]}"


def read_counters(connection: Connection) -> dict[str, int]:
    return dict(connection.execute(select(orm.Counter.prefix, orm.Counter.last)).all())


def save_counters(connection: Connection, counters: dict[str, int]) -> None:
    sent = insert(orm.Counter)
    execute_each(
        connection,
        sent.on_conflict_do_update(index_elements=[orm.Counter.prefix], set_={"last": sent.excluded.last}),
        [{"prefix": prefix, "last": last} for prefix, last in counters.items()],
    )


def add_entities(connection: Connection, entities: list[EntityId]) -> None:
    execute_each(connection, insert(orm.Entity), [{"id": entity} for entity in entities])


def list_claim_entities(claim: Claim) -> list[EntityId]:
    match claim.value:
        case EntityValue(id=value):
            return [claim.property, value]
        case _:
            return [claim.property]


@cache
def build_entities_select() -> Select[str]:
    return select(orm.Entity.id).where(orm.Entity.id.in_(build_set("entities", str)))


def find_known_entities(connection: Connection, entities: Collection[str]) -> set[EntityId]:
    return set(connection.scalars(build_entities_select(), {"entities": list(entities)}))


def check_entity(connection: Connection, entity: str) -> None:
    if entity not in find_known_entities(connection, [entity]):
        raise UnknownEntity(entity)


def list_entities(connection: Connection) -> list[EntityId]:
    return list(
        connection.scalars(
            select(orm.Entity.id).order_by(func.substr(orm.Entity.id, 1, 1), build_number_order(orm.Entity.id))
        )
    )


@cache
def build_references_select() -> Select[str]:
    return select(orm.Reference.id).where(orm.Reference.id.in_(build_set("references", str)))


def find_known_references(connection: Connection, references: Collection[str]) -> set[str]:
    return set(connection.scalars(build_references_select(), {"references": list(references)}))


@cache
def build_materials_select() -> Select[str, str]:
    return select(orm.Reference.material, orm.Reference.id).where(
        orm.Reference.agent == bindparam("agent", type_=orm.Reference.agent.type),
        orm.Reference.material.in_(build_set("materials", str)),
    )


def ensure_references(connection: Connection, agent: Agent, materials: Sequence[str]) -> dict[str, str]:
    found = connection.execute(build_materials_select(), {"agent": agent, "materials": list(materials)})
    known = dict(found.all())
    counters = read_counters(connection)
    made = {
        material: take_id(counters, "R") for material in dict.fromkeys(each for each in materials if each not in known)
    }
    execute_each(
        connection,
        insert(orm.Reference),
        [{"id": reference, "agent": agent, "material": material} for material, reference in made.items()],
    )
    save_counters(connection, counters)
    return {**known, **made}


def list_references(connection: Connection) -> list[Reference]:
    return [
        Reference(id=found, agent=agent, material=material)
        for found, agent, material in connection.execute(
            select(orm.Reference.id, orm.Reference.agent, orm.Reference.material).order_by(
                build_number_order(orm.Reference.id)
            )
        )
    ]
