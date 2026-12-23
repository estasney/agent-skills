from functools import cache

from sqlalchemy import Connection, Select, bindparam, delete, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.records import Change, EntityId


def apply_term_change(connection: Connection, change: Change) -> None:
    body = change.body
    if body.set_label:
        set_label(connection, change.entity, change.seq, body.label)
    if body.set_description:
        set_description(connection, change.entity, change.seq, body.description)
    change_aliases(connection, change.entity, body.aliases_removed, body.aliases_added)
    if body.redirect is not None:
        add_redirect(connection, change.entity, body.redirect)


def set_label(connection: Connection, entity: EntityId, seq: int, label: str | None) -> None:
    connection.execute(delete(orm.Label).where(orm.Label.entity == entity))
    if label is not None:
        connection.execute(insert(orm.Label), {"entity": entity, "label": label})
    connection.execute(
        update(orm.LabelHistory)
        .where(orm.LabelHistory.entity == entity, orm.LabelHistory.to_seq.is_(None))
        .values(to_seq=seq)
    )
    connection.execute(insert(orm.LabelHistory), {"entity": entity, "label": label, "from_seq": seq, "to_seq": None})


def set_description(connection: Connection, entity: EntityId, seq: int, description: str | None) -> None:
    connection.execute(delete(orm.Description).where(orm.Description.entity == entity))
    if description is not None:
        connection.execute(
            insert(orm.Description), {"entity": entity, "description": description, "key": normalize(description)}
        )
    connection.execute(
        update(orm.DescriptionHistory)
        .where(orm.DescriptionHistory.entity == entity, orm.DescriptionHistory.to_seq.is_(None))
        .values(to_seq=seq)
    )
    connection.execute(
        insert(orm.DescriptionHistory), {"entity": entity, "description": description, "from_seq": seq, "to_seq": None}
    )


def change_aliases(connection: Connection, entity: EntityId, removed: list[str], added: list[str]) -> None:
    execute_each(
        connection,
        delete(orm.Alias).where(orm.Alias.entity == entity, orm.Alias.alias == bindparam("removed")),
        [{"removed": each} for each in removed],
    )
    execute_each(connection, insert(orm.Alias), [{"entity": entity, "alias": each} for each in added])


def add_redirect(connection: Connection, entity: EntityId, target: EntityId) -> None:
    connection.execute(insert(orm.Redirect), {"entity": entity, "target": target})


def list_names(connection: Connection, entity: str) -> list[str]:
    label = read_label(connection, entity)
    return [*([label] if label is not None else []), *list_aliases(connection, entity)]


def list_descriptions(connection: Connection, entity: EntityId) -> list[str]:
    return list(
        dict.fromkeys(
            found
            for found in connection.scalars(
                select(orm.DescriptionHistory.description)
                .where(orm.DescriptionHistory.entity == entity)
                .order_by(orm.DescriptionHistory.from_seq)
            )
            if found is not None
        )
    )


@cache
def build_described_select() -> Select[str, str]:
    return (
        select(orm.Description.entity, orm.Label.label)
        .join(orm.Label, orm.Label.entity == orm.Description.entity)
        .where(orm.Description.key == bindparam("key"))
        .order_by(build_number_order(orm.Description.entity))
    )


def list_described(connection: Connection, description: str) -> list[tuple[EntityId, str]]:
    return list(connection.execute(build_described_select(), {"key": normalize(description)}))


@cache
def build_label_select() -> Select[str]:
    return select(orm.Label.label).where(orm.Label.entity == bindparam("entity"))


def read_label(connection: Connection, entity: str) -> str | None:
    return connection.scalar(build_label_select(), {"entity": entity})


@cache
def build_description_select() -> Select[str]:
    return select(orm.Description.description).where(orm.Description.entity == bindparam("entity"))


def read_description(connection: Connection, entity: str) -> str | None:
    return connection.scalar(build_description_select(), {"entity": entity})


@cache
def build_aliases_select() -> Select[str]:
    return select(orm.Alias.alias).where(orm.Alias.entity == bindparam("entity")).order_by(orm.Alias.alias)


def list_aliases(connection: Connection, entity: str) -> list[str]:
    return list(connection.scalars(build_aliases_select(), {"entity": entity}))


def read_redirect(connection: Connection, entity: str) -> EntityId | None:
    return connection.scalar(select(orm.Redirect.target).where(orm.Redirect.entity == entity))


def list_redirects(connection: Connection) -> list[tuple[EntityId, EntityId]]:
    return list(
        connection.execute(
            select(orm.Redirect.entity, orm.Redirect.target).order_by(build_number_order(orm.Redirect.entity))
        )
    )


def follow_redirects(connection: Connection, entity: str) -> EntityId:
    seen = [entity]
    while (found := read_redirect(connection, seen[-1])) is not None and found not in seen:
        seen.append(found)
    return seen[-1]
