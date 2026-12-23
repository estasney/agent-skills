from sqlalchemy import Connection, bindparam, delete, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.records import Change, EntityId


def apply_mention_change(connection: Connection, change: Change) -> None:
    execute_each(
        connection,
        delete(orm.EntityMention).where(
            orm.EntityMention.annotation == bindparam("removed"), orm.EntityMention.entity == change.entity
        ),
        [{"removed": each} for each in change.body.mentions_removed],
    )
    execute_each(
        connection,
        insert(orm.EntityMention),
        [{"annotation": each, "entity": change.entity} for each in change.body.mentions_added],
    )


def list_annotations(connection: Connection, entity: str) -> list[int]:
    return list(
        connection.scalars(
            select(orm.EntityMention.annotation)
            .where(orm.EntityMention.entity == entity)
            .order_by(orm.EntityMention.annotation)
        )
    )


def find_holders(connection: Connection, annotations: list[int]) -> dict[EntityId, list[int]]:
    held: dict[EntityId, list[int]] = {}
    for annotation in annotations:
        for entity in connection.scalars(
            select(orm.EntityMention.entity).where(orm.EntityMention.annotation == annotation)
        ):
            held.setdefault(entity, []).append(annotation)
    return held
