from functools import cache
from pathlib import Path, PurePosixPath
from typing import TypedDict
from urllib.parse import unquote, urlparse

from sqlalchemy import Connection, Select, and_, bindparam, func, select
from sqlalchemy.orm import aliased

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities import is_removed
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.queries.folders import build_files_select
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.records import EntityId, EntityValue, StringValue
from agent_skills_mcp.atlas.statements import find_subjects, list_statements
from agent_skills_mcp.atlas.terms import read_label
from agent_skills_mcp.atlas.vocabulary import Start


class InventoryTerms(TypedDict):
    label: str
    description: str
    add_aliases: list[str]


def build_inventory_terms(path: Path, start: Start) -> InventoryTerms:
    name = path.name
    return InventoryTerms(
        label=str(path),
        description="file in the inventory" if start == Start.FILE else "directory in the inventory",
        add_aliases=[name] if normalize(name) else [],
    )


def make_relative(top: str | None, label: str | None, path: str) -> str:
    match top, label:
        case str(), str():
            return str(PurePosixPath(label).relative_to(top))
        case _:
            return path


@cache
def build_path_select() -> Select[str, str, str]:
    return (
        select(orm.Reference.material, orm.Current.property, orm.Current.value)
        .select_from(orm.Current)
        .join(orm.CurrentReference, orm.CurrentReference.statement == orm.Current.statement)
        .join(orm.Reference, orm.Reference.id == orm.CurrentReference.reference)
        .where(
            orm.Current.subject == bindparam("entity"),
            orm.Current.property.in_((Start.PATH.value, Start.LOCATION.value)),
            orm.Current.value_type == "string",
        )
        .order_by(build_number_order(orm.Current.statement), build_number_order(orm.Reference.id))
        .limit(1)
    )


def find_path(connection: Connection, entity: str) -> Path | None:
    match connection.execute(build_path_select(), {"entity": entity}).one_or_none():
        case None:
            return None
        case (survey, Start.PATH, path):
            return Path(unquote(urlparse(survey).path)) / path
        case (survey, _, _):
            return Path(unquote(urlparse(survey).path))


def read_kind(connection: Connection, entity: str) -> Start:
    return (
        Start.FILE
        if any(
            each.property == Start.INSTANCE_OF and each.value == EntityValue(id=Start.FILE)
            for each in list_statements(connection, entity)
        )
        else Start.DIRECTORY
    )


def find_inventoried(connection: Connection, path: str) -> EntityId | None:
    found = connection.scalars(
        select(orm.Label.entity).where(orm.Label.label == path).order_by(build_number_order(orm.Label.entity))
    ).all()
    return next((entity for entity in found if is_inventoried(connection, entity)), None)


def is_inventoried(connection: Connection, entity: str) -> bool:
    return any(
        statement.property == Start.INSTANCE_OF
        and statement.value in (EntityValue(id=Start.FILE), EntityValue(id=Start.DIRECTORY))
        for statement in list_statements(connection, entity)
    )


def list_files(connection: Connection, source: str) -> list[tuple[EntityId, str, str | None]]:
    top = read_label(connection, source)
    found = [
        (entity, make_relative(top, label, path), reason)
        for entity, label, path, reason in connection.execute(build_files_select(source))
    ]
    return sorted(found, key=lambda each: each[1])


def list_untagged(connection: Connection, source: EntityId) -> set[str]:
    return {entry for _, entry, reason in list_files(connection, source) if reason is None}


def find_source(connection: Connection, root: Path) -> EntityId | None:
    found = [
        entity
        for entity in find_subjects(connection, Start.LOCATION, StringValue(value=root.as_uri()))
        if not is_removed(connection, entity)
    ]
    return found[0] if found else None


def list_file_versions(connection: Connection) -> list[tuple[EntityId, str]]:
    kind, content = aliased(orm.Current), aliased(orm.Current)
    return [
        (file, version)
        for file, version, _ in connection.execute(
            select(kind.subject, content.value, func.max(build_number_order(content.statement)))
            .join(
                content,
                and_(
                    content.subject == kind.subject,
                    content.property == Start.CONTENT_HASH.value,
                    content.value_type == "string",
                ),
            )
            .where(
                kind.property == Start.INSTANCE_OF.value,
                kind.value_type == "entity",
                kind.value == Start.FILE.value,
            )
            .group_by(kind.subject)
            .order_by(build_number_order(kind.subject))
        )
    ]
