from sqlalchemy import Connection

from agent_skills_mcp.atlas.ids import check_entity
from agent_skills_mcp.atlas.marks import ItemRef, list_mentions
from agent_skills_mcp.atlas.places import read_path
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.terms import follow_redirects, list_aliases, read_description, read_label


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


def read_entity(connection: Connection, entity: EntityId) -> Found:
    check_entity(connection, entity)
    target = follow_redirects(connection, entity)
    return Found(
        id=target,
        redirected_from=None if target == entity else entity,
        label=read_label(connection, target),
        description=read_description(connection, target),
        aliases=list_aliases(connection, target),
    )


def find_mentions(connection: Connection, entity: EntityId) -> list[Mentioned]:
    check_entity(connection, entity)
    target = follow_redirects(connection, entity)
    rows = list_mentions(connection, target)
    paths = {file: str(read_path(connection, file)) for file in {each.file for each in rows}}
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
