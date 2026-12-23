from sqlalchemy import Connection

from agent_skills_mcp.atlas.ids import UnknownEntity, check_entity, find_known_entities
from agent_skills_mcp.atlas.marks import ItemRef, list_mentions
from agent_skills_mcp.atlas.places import find_paths
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.terms import follow_redirects, list_aliases, read_descriptions, read_labels


class Found(Closed):
    id: EntityId
    redirected_from: EntityId | None = None
    label: str | None
    description: str | None
    aliases: list[str]


class FoundMention(Closed):
    asked: EntityId
    entity: EntityId
    item: ItemRef
    path: str
    quote: str
    line: int | None


class Mentioned(Closed):
    entity: EntityId
    redirected_from: EntityId | None = None
    item: ItemRef
    file: str
    line: int
    quote: str


class NoLine(LookupError):
    def __init__(self, missing: list[tuple[EntityId, str, str]]) -> None:
        super().__init__(missing)
        self.missing = missing


def require_lines(found: list[FoundMention]) -> list[Mentioned]:
    if missing := [(each.asked, each.path, each.quote) for each in found if each.line is None]:
        raise NoLine(missing)
    return [
        Mentioned(
            entity=each.entity,
            redirected_from=None if each.entity == each.asked else each.asked,
            item=each.item,
            file=each.path,
            line=each.line,
            quote=each.quote,
        )
        for each in found
        if each.line is not None
    ]


def read_entities(connection: Connection, entities: list[EntityId]) -> list[Found]:
    known = find_known_entities(connection, entities)
    if unknown := [each for each in entities if each not in known]:
        raise UnknownEntity(unknown[0])
    targets = follow_redirects(connection, entities)
    labels = read_labels(connection, targets.values())
    descriptions = read_descriptions(connection, targets.values())
    aliases = list_aliases(connection, targets.values())
    return [
        Found(
            id=targets[entity],
            redirected_from=None if targets[entity] == entity else entity,
            label=labels.get(targets[entity]),
            description=descriptions.get(targets[entity]),
            aliases=aliases[targets[entity]],
        )
        for entity in entities
    ]


def find_mentions(connection: Connection, entity: EntityId) -> list[FoundMention]:
    check_entity(connection, entity)
    target = follow_redirects(connection, [entity])[entity]
    rows = list_mentions(connection, target)
    files = {each.file for each in rows}
    paths = find_paths(connection, files)
    labels = read_labels(connection, files)
    return [
        FoundMention(
            asked=entity,
            entity=target,
            item=each.item,
            path=str(paths.get(each.file) or labels.get(each.file) or each.file),
            quote=each.quote,
            line=each.line,
        )
        for each in rows
    ]
