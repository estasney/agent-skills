from sqlalchemy import Connection

from agent_skills_mcp.atlas.ids import check_entity
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.records import EntityId
from agent_skills_mcp.atlas.statements import has_statements
from agent_skills_mcp.atlas.terms import (
    follow_redirects,
    list_aliases,
    list_described,
    read_description,
    read_label,
    read_redirect,
)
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


def check_live(connection: Connection, entity: str) -> None:
    check_entity(connection, entity)
    target = read_redirect(connection, entity)
    if target is not None:
        raise Redirected(entity, follow_redirects(connection, entity))


def check_unique(connection: Connection, label: str | None, description: str | None, besides: set[str]) -> None:
    if label is None or description is None:
        return
    for entity, found in list_described(connection, description):
        if entity not in besides and not is_built_in(entity) and normalize(found) == normalize(label):
            raise Duplicate(entity, label, description)


def is_removed(connection: Connection, entity: str) -> bool:
    return (
        read_label(connection, entity) is None
        and read_description(connection, entity) is None
        and not list_aliases(connection, entity)
        and not has_statements(connection, entity)
    )


def require_changeable(connection: Connection, entity: EntityId) -> EntityId:
    check_entity(connection, entity)
    target = follow_redirects(connection, entity)
    if is_built_in(target):
        raise BuiltIn(target)
    if is_removed(connection, target):
        raise RemovedEntity(target)
    return target
