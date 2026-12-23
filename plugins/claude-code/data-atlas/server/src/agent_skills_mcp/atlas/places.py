from collections.abc import Collection
from functools import cache
from pathlib import Path, PurePosixPath
from typing import TypedDict
from urllib.parse import unquote, urlparse

from sqlalchemy import ColumnElement, Connection, Select, and_, exists, func, select
from sqlalchemy.orm import aliased

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.queries.folders import build_files_select
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import EntityId, EntityValue, Statement, StringValue
from agent_skills_mcp.atlas.statements import find_subjects
from agent_skills_mcp.atlas.terms import read_labels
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
def build_paths_select() -> Select[str, str, str, str]:
    return (
        select(orm.Current.subject, orm.Reference.material, orm.Current.property, orm.Current.value)
        .select_from(orm.Current)
        .join(orm.CurrentReference, orm.CurrentReference.statement == orm.Current.statement)
        .join(orm.Reference, orm.Reference.id == orm.CurrentReference.reference)
        .where(
            orm.Current.subject.in_(build_set("entities", str)),
            orm.Current.property.in_((Start.PATH.value, Start.LOCATION.value)),
            orm.Current.value_type == "string",
        )
        .order_by(build_number_order(orm.Current.statement), build_number_order(orm.Reference.id))
    )


def find_paths(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, Path]:
    rows = connection.execute(build_paths_select(), {"entities": list(entities)}).all()
    roots = {survey: Path(unquote(urlparse(survey).path)) for survey in {survey for _, survey, _, _ in rows}}
    found: dict[EntityId, Path] = {}
    for entity, survey, prop, value in rows:
        if entity not in found:
            found[entity] = roots[survey] / value if prop == Start.PATH else roots[survey]
    return found


def read_kind(statements: list[Statement]) -> Start:
    return (
        Start.FILE
        if any(each.property == Start.INSTANCE_OF and each.value == EntityValue(id=Start.FILE) for each in statements)
        else Start.DIRECTORY
    )


def is_inventoried(statements: list[Statement]) -> bool:
    return any(
        each.property == Start.INSTANCE_OF
        and each.value in (EntityValue(id=Start.FILE), EntityValue(id=Start.DIRECTORY))
        for each in statements
    )


def build_inventoried_condition() -> ColumnElement[bool]:
    return and_(
        orm.Current.property == Start.INSTANCE_OF.value,
        orm.Current.value_type == "entity",
        orm.Current.value.in_((Start.FILE.value, Start.DIRECTORY.value)),
    )


@cache
def build_inventoried_select() -> Select[str, str]:
    return (
        select(orm.Label.label, orm.Label.entity)
        .where(
            orm.Label.label.in_(build_set("paths", str)),
            exists().where(orm.Current.subject == orm.Label.entity, build_inventoried_condition()),
        )
        .order_by(build_number_order(orm.Label.entity).desc())
    )


def find_inventoried(connection: Connection, paths: Collection[str]) -> dict[str, EntityId]:
    return dict(connection.execute(build_inventoried_select(), {"paths": list(paths)}).all())


def list_unlabeled(connection: Connection) -> list[EntityId]:
    return list(
        connection.scalars(
            select(orm.Entity.id)
            .where(
                exists().where(orm.Current.subject == orm.Entity.id, build_inventoried_condition()),
                ~exists().where(orm.Label.entity == orm.Entity.id),
            )
            .order_by(func.substr(orm.Entity.id, 1, 1), build_number_order(orm.Entity.id))
        )
    )


def list_files(connection: Connection, source: str) -> list[tuple[EntityId, str, str | None]]:
    top = read_labels(connection, [source]).get(source)
    found = [
        (entity, make_relative(top, label, path), reason)
        for entity, label, path, reason in connection.execute(build_files_select(source))
    ]
    return sorted(found, key=lambda each: each[1])


def list_untagged(connection: Connection, source: EntityId) -> set[str]:
    return {entry for _, entry, reason in list_files(connection, source) if reason is None}


def find_source(connection: Connection, root: Path) -> EntityId | None:
    return next(iter(find_subjects(connection, Start.LOCATION, StringValue(value=root.as_uri()))), None)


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
