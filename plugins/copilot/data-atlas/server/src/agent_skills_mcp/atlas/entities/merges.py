from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import Connection, NotNullable, or_, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities.history import append_changes
from agent_skills_mcp.atlas.entities.names import find_targets
from agent_skills_mcp.atlas.errors import ItemsRefused, Refusal
from agent_skills_mcp.atlas.models.changes import Absorbed, Agent
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.queries.sets import build_set


def merge_entities(connection: Connection, agent: Agent, entities: Sequence[int], now: datetime) -> int:
    kept, *gone = sorted(require_targets(connection, entities))
    absorb_entities(connection, agent, kept, gone, now)
    return kept


def require_targets(connection: Connection, entities: Sequence[int]) -> set[int]:
    targets = find_targets(connection, entities)
    files = set(
        connection.scalars(
            select(orm.File.entity).where(orm.File.entity.in_(build_set("targets", list[int]))),
            {"targets": list(targets.values())},
        )
    )
    refusals: dict[int, Refusal] = {}
    for index, entity in enumerate(entities):
        if entity not in targets:
            refusals[index] = Refusal(
                "entities",
                f"{Letter.ENTITY.format_id(entity)} is not an entity in the database",
                "the id of an entity such as a result of search_entities",
            )
        elif targets[entity] in files:
            refusals[index] = Refusal(
                "entities",
                f"{Letter.ENTITY.format_id(targets[entity])} is a file or directory in the inventory "
                "and cannot be merged. A merge says that entities are the same thing. "
                "A link from a thing to the file that defines it is not supported",
                "the id of an entity that is not a file or directory in the inventory",
            )
    if refusals:
        raise ItemsRefused(refusals)
    found = set(targets.values())
    if len(found) == 1:
        raise Refusal(
            "entities",
            f"Every id in the list leads to {Letter.ENTITY.format_id(min(found))}",
            "ids of different entities",
        )
    return found


def absorb_entities(connection: Connection, agent: Agent, kept: int, gone: Collection[int], now: datetime) -> None:
    names: dict[int, list[str]] = {entity: [] for entity in gone}
    for entity, name in connection.execute(
        select(orm.Name.entity, orm.Name.name)
        .where(orm.Name.entity.in_(build_set("gone", list[int])))
        .order_by(orm.Name.entity, orm.Name.name),
        {"gone": list(gone)},
    ):
        names[entity].append(name)
    items: dict[int, list[int]] = {entity: [] for entity in gone}
    for item, entity in connection.execute(
        select(orm.Item.id, NotNullable(orm.Item.entity))
        .where(orm.Item.entity.in_(build_set("gone", list[int])))
        .order_by(orm.Item.id),
        {"gone": list(gone)},
    ):
        items[entity].append(item)
    connection.execute(
        update(orm.Name)
        .prefix_with("OR IGNORE")
        .where(orm.Name.entity.in_(build_set("gone", list[int])))
        .values(entity=kept),
        {"gone": list(gone)},
    )
    connection.execute(
        update(orm.Item).where(orm.Item.entity.in_(build_set("gone", list[int]))).values(entity=kept),
        {"gone": list(gone)},
    )
    connection.execute(
        update(orm.Entity)
        .where(
            or_(
                orm.Entity.id.in_(build_set("gone", list[int])),
                orm.Entity.merged_into.in_(build_set("gone", list[int])),
            )
        )
        .values(merged_into=kept),
        {"gone": list(gone)},
    )
    append_changes(
        connection,
        agent,
        now,
        [(kept, Absorbed(entity=entity, names=names[entity], items=items[entity])) for entity in sorted(gone)],
    )
