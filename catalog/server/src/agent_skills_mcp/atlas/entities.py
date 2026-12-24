from collections.abc import Collection
from functools import cache

from sqlalchemy import Connection, Select, and_, case, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.holding import Holding, read_holdings
from agent_skills_mcp.atlas.ids import check_entity
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.places import build_inventoried_condition, get_inventory_path
from agent_skills_mcp.atlas.queries.joins import prevent_index_use
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import EntityId
from agent_skills_mcp.atlas.terms import follow_redirects
from agent_skills_mcp.atlas.vocabulary import is_built_in


class Redirected(KeyError):
    def __init__(self, entity: EntityId, target: EntityId) -> None:
        super().__init__(entity, target)
        self.entity = entity
        self.target = target


class BuiltIn(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


class RemovedEntity(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


class Duplicate(ValueError):
    def __init__(self, entity: EntityId, label: str, description: str) -> None:
        super().__init__(entity, label, description)
        self.entity = entity
        self.label = label
        self.description = description


type NameOwners = dict[tuple[str, str], dict[EntityId, str | None]]


@cache
def build_name_owners_select() -> Select[str, str, str, str | None]:
    return (
        select(
            orm.TermName.entity,
            orm.TermName.key,
            orm.Description.key,
            case((build_inventoried_condition(orm.TermName.entity), orm.TermName.name)),
        )
        .join(orm.Label, and_(orm.Label.entity == orm.TermName.entity, orm.Label.label == orm.TermName.name))
        .join(orm.Description, orm.Description.entity == orm.TermName.entity)
        .where(
            orm.TermName.key.in_(build_set("labels", str)),
            prevent_index_use(orm.Description.key).in_(build_set("descriptions", str)),
        )
    )


def find_name_owners(connection: Connection, labels: Collection[str], descriptions: Collection[str]) -> NameOwners:
    owners: NameOwners = {}
    for entity, label, description, path in connection.execute(
        build_name_owners_select(),
        {"labels": [normalize(each) for each in labels], "descriptions": [normalize(each) for each in descriptions]},
    ):
        owners.setdefault((label, description), {})[entity] = path
    return owners


def build_name_key(holding: Holding) -> tuple[str, str] | None:
    if holding.label is None or holding.description is None:
        return None
    return normalize(holding.label), normalize(holding.description)


def move_name(owners: NameOwners, before: Holding, after: Holding) -> None:
    if (left := build_name_key(before)) is not None:
        owners.setdefault(left, {}).pop(before.entity, None)
    if (taken := build_name_key(after)) is not None:
        owners.setdefault(taken, {})[after.entity] = get_inventory_path(after.label, after.statements)


def check_unique(
    owners: NameOwners,
    label: str | None,
    description: str | None,
    path: str | None,
    besides: Collection[EntityId],
) -> None:
    if label is None or description is None:
        return
    same = owners.get((normalize(label), normalize(description)), {})
    if others := [
        entity
        for entity, held in same.items()
        if entity not in besides and not is_built_in(entity) and (path is None or held is None or path == held)
    ]:
        raise Duplicate(min(others, key=lambda each: int(each[1:])), label, description)


def is_removed(holding: Holding) -> bool:
    return holding.label is None and holding.description is None and not holding.aliases and not holding.statements


def require_changeable(connection: Connection, entity: EntityId) -> EntityId:
    check_entity(connection, entity)
    target = follow_redirects(connection, [entity])[entity]
    if is_built_in(target):
        raise BuiltIn(target)
    if is_removed(read_holdings(connection, [target])[target]):
        raise RemovedEntity(target)
    return target
