from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, exists, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities.history import append_changes
from agent_skills_mcp.atlas.entities.names import add_names, find_same_terms, find_targets, normalize, store_names
from agent_skills_mcp.atlas.errors.entities import NothingToEdit, PathNamed, TermsTaken, UnknownTarget
from agent_skills_mcp.atlas.models.changes import Agent, Created, Described, Relabeled


def edit_terms(
    connection: Connection,
    agent: Agent,
    entity: int,
    label: str | None,
    description: str | None,
    aliases: Sequence[str] | None,
    now: datetime,
) -> None:
    if label is None and description is None and not aliases:
        raise NothingToEdit
    target = find_targets(connection, [entity]).get(entity)
    if target is None:
        raise UnknownTarget("entity", entity)
    held = connection.execute(
        select(
            orm.Entity.label,
            orm.Entity.description,
            exists().where(orm.File.entity == orm.Entity.id).label("is_file"),
        ).where(orm.Entity.id == target)
    ).one()
    if held.is_file and not (label is None and description is None):
        raise PathNamed(target)
    before = Created(label=held.label, description=held.description)
    after = Created(
        label=held.label if label is None else label,
        description=held.description if description is None else description,
    )
    if after != before:
        refuse_taken_terms(connection, target, after)
    if after.label != before.label:
        change_label(connection, agent, target, before.label, after.label, now)
    if after.description != before.description:
        change_description(connection, agent, target, before.description, after.description, now)
    if aliases:
        add_names(connection, agent, {target: aliases}, now)


def refuse_taken_terms(connection: Connection, entity: int, terms: Created) -> None:
    for holders in find_same_terms(connection, [terms]).values():
        for holder in holders:
            if holder != entity:
                raise TermsTaken(holder)


def change_label(connection: Connection, agent: Agent, entity: int, before: str, after: str, now: datetime) -> None:
    connection.execute(
        update(orm.Entity).where(orm.Entity.id == entity).values(label=after, label_key=normalize(after))
    )
    store_names(connection, [(entity, after)])
    append_changes(connection, agent, now, [(entity, Relabeled(before=before, after=after))])


def change_description(
    connection: Connection, agent: Agent, entity: int, before: str, after: str, now: datetime
) -> None:
    connection.execute(
        update(orm.Entity).where(orm.Entity.id == entity).values(description=after, description_key=normalize(after))
    )
    append_changes(connection, agent, now, [(entity, Described(before=before, after=after))])
