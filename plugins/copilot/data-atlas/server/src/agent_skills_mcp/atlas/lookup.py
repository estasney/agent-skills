from sqlalchemy import Connection

from agent_skills_mcp.atlas.ids import UnknownEntity, check_entity, find_known_entities
from agent_skills_mcp.atlas.marks import ItemRef, list_mentions
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.terms import follow_redirects, list_aliases, read_descriptions, read_labels


class Found(Closed):
    id: EntityId
    redirected_from: EntityId | None = None
    label: str | None
    description: str | None
    aliases: list[str]


class Mentioned(Closed):
    entity: EntityId
    redirected_from: EntityId | None = None
    item: ItemRef
    file: str
    line: int
    quote: str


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


def find_mentions(connection: Connection, entity: EntityId) -> list[Mentioned]:
    check_entity(connection, entity)
    target = follow_redirects(connection, [entity])[entity]
    rows = list_mentions(connection, target)
    paths = read_labels(connection, {each.file for each in rows})
    return [
        Mentioned(
            entity=target,
            redirected_from=None if target == entity else entity,
            item=each.item,
            file=paths[each.file],
            line=each.line,
            quote=each.quote,
        )
        for each in rows
    ]
