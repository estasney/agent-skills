from collections.abc import Collection, Sequence
from functools import cache

from sqlalchemy import Connection, Select, bindparam, delete, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import Change, EntityId
from agent_skills_mcp.atlas.settling import settle_pairs


def apply_mention_changes(connection: Connection, changes: Sequence[Change]) -> None:
    removed, added = settle_pairs(
        [
            ((annotation, change.entity), is_added)
            for change in changes
            for is_added, annotations in ((False, change.body.mentions_removed), (True, change.body.mentions_added))
            for annotation in annotations
        ]
    )
    execute_each(
        connection,
        delete(orm.EntityMention).where(
            orm.EntityMention.annotation == bindparam("removed"), orm.EntityMention.entity == bindparam("holder")
        ),
        [{"removed": annotation, "holder": entity} for annotation, entity in removed],
    )
    execute_each(
        connection,
        insert(orm.EntityMention),
        [{"annotation": annotation, "entity": entity} for annotation, entity in added],
    )


@cache
def build_annotations_select() -> Select[str, int]:
    return (
        select(orm.EntityMention.entity, orm.EntityMention.annotation)
        .where(orm.EntityMention.entity.in_(build_set("entities", str)))
        .order_by(orm.EntityMention.annotation)
    )


def list_annotations(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, list[int]]:
    held: dict[EntityId, list[int]] = {entity: [] for entity in entities}
    for entity, annotation in connection.execute(build_annotations_select(), {"entities": list(entities)}):
        held[entity].append(annotation)
    return held


@cache
def build_holders_select() -> Select[int, str]:
    return select(orm.EntityMention.annotation, orm.EntityMention.entity).where(
        orm.EntityMention.annotation.in_(build_set("annotations", int))
    )


def find_holders(connection: Connection, annotations: list[int]) -> dict[EntityId, list[int]]:
    holders = dict(connection.execute(build_holders_select(), {"annotations": annotations}).all())
    held: dict[EntityId, list[int]] = {}
    for annotation in annotations:
        if annotation in holders:
            held.setdefault(holders[annotation], []).append(annotation)
    return held
