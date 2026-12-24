from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, exists, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities.history import append_changes
from agent_skills_mcp.atlas.entities.names import add_names, find_same_terms, find_targets, normalize, store_names
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.models.changes import Agent, Created, Described, Relabeled
from agent_skills_mcp.atlas.models.ids import Letter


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
        raise Refusal(
            "label",
            "An edit needs a label, a description or aliases",
            "at least one of label, description and aliases",
        )
    target = find_targets(connection, [entity]).get(entity)
    if target is None:
        raise Refusal(
            "entity",
            f"{Letter.ENTITY.format_id(entity)} is not an entity in the database",
            "the id of an entity such as a result of search_entities",
        )
    held = connection.execute(
        select(
            orm.Entity.label,
            orm.Entity.description,
            exists().where(orm.File.entity == orm.Entity.id).label("is_file"),
        ).where(orm.Entity.id == target)
    ).one()
    if held.is_file and not (label is None and description is None):
        raise Refusal(
            "entity",
            f"{Letter.ENTITY.format_id(target)} is a file or directory in the inventory. Its label is its path. "
            "Its label and description cannot be edited",
            "only new aliases for this entity or the id of another entity",
        )
    before = Created(label=held.label, description=held.description)
    after = Created(
        label=held.label if label is None else label,
        description=held.description if description is None else description,
    )
    if after != before and (others := set(find_same_terms(connection, [after]).get(after, [])) - {target}):
        holder = Letter.ENTITY.format_id(min(others))
        raise Refusal(
            "description" if label is None else "label",
            f"{holder} already has this label and description",
            f"a label or description that tells the entity apart from {holder}. "
            f"Or use merge_entities when it is the same thing as {holder}",
        )
    if after.label != before.label:
        change_label(connection, agent, target, before.label, after.label, now)
    if after.description != before.description:
        change_description(connection, agent, target, before.description, after.description, now)
    if aliases:
        add_names(connection, agent, {target: aliases}, now)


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
