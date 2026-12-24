from collections.abc import Collection, Sequence
from functools import cache
from pathlib import Path
from typing import TypedDict

from sqlalchemy import ColumnElement, Connection, Select, exists, select
from sqlalchemy.orm import InstrumentedAttribute

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import require_value
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.queries.folders import build_files_select
from agent_skills_mcp.atlas.queries.joins import prevent_index_use
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import Claim, EntityId, EntityValue, Statement, StringValue
from agent_skills_mcp.atlas.statements import find_subjects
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


def read_path(connection: Connection, entity: EntityId) -> Path:
    return Path(connection.execute(select(orm.Label.label).where(orm.Label.entity == entity)).scalar_one())


def read_kind(statements: list[Statement]) -> Start:
    return (
        Start.FILE
        if any(each.property == Start.INSTANCE_OF and each.value == EntityValue(id=Start.FILE) for each in statements)
        else Start.DIRECTORY
    )


def is_inventoried(claims: Sequence[Claim | Statement]) -> bool:
    return any(
        each.property == Start.INSTANCE_OF
        and each.value in (EntityValue(id=Start.FILE), EntityValue(id=Start.DIRECTORY))
        for each in claims
    )


def get_inventory_path(label: str | None, claims: Sequence[Claim | Statement]) -> str | None:
    return label if is_inventoried(claims) else None


def build_inventoried_condition(entity: InstrumentedAttribute[str]) -> ColumnElement[bool]:
    return exists().where(
        orm.Current.subject == entity,
        orm.Current.property == Start.INSTANCE_OF.value,
        prevent_index_use(orm.Current.value_type) == "entity",
        prevent_index_use(orm.Current.value).in_((Start.FILE.value, Start.DIRECTORY.value)),
    )


@cache
def build_inventoried_select() -> Select[str, str]:
    return (
        select(orm.Label.label, orm.Label.entity)
        .where(
            orm.Label.label.in_(build_set("paths", str)),
            build_inventoried_condition(orm.Label.entity),
        )
        .order_by(build_number_order(orm.Label.entity).desc())
    )


def find_inventoried(connection: Connection, paths: Collection[str]) -> dict[str, EntityId]:
    return dict(connection.execute(build_inventoried_select(), {"paths": list(paths)}).all())


def list_files(connection: Connection, source: str) -> list[tuple[EntityId, str, str | None]]:
    depth = len(read_path(connection, source).parts)
    found = [
        (entity, "/".join(Path(require_value(label, "label", entity)).parts[depth:]) or ".", reason)
        for entity, label, reason in connection.execute(build_files_select(source)).all()
    ]
    return sorted(found, key=lambda each: each[1])


def list_untagged(connection: Connection, source: EntityId) -> set[str]:
    return {entry for _, entry, reason in list_files(connection, source) if reason is None}


def find_source(connection: Connection, root: Path) -> EntityId | None:
    return next(iter(find_subjects(connection, Start.LOCATION, StringValue(value=root.as_uri()))), None)
