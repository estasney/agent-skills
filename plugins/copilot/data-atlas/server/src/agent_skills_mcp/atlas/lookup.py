from sqlalchemy import Connection

from agent_skills_mcp.atlas.ids import check_entity
from agent_skills_mcp.atlas.marks import ItemRef, list_mentions
from agent_skills_mcp.atlas.places import find_path
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.terms import follow_redirects, list_aliases, read_description, read_label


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


def find_mentions(connection: Connection, entity: EntityId) -> list[FoundMention]:
    check_entity(connection, entity)
    target = follow_redirects(connection, entity)
    rows = list_mentions(connection, target)
    paths = {
        file: str(find_path(connection, file) or read_label(connection, file) or file)
        for file in {each.file for each in rows}
    }
    return [
        FoundMention(
            asked=entity, entity=target, item=each.item, path=paths[each.file], quote=each.quote, line=each.line
        )
        for each in rows
    ]
