from agent_skills_mcp.atlas.ids import IdStore
from agent_skills_mcp.atlas.marks import ItemRef, MarkStore
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.terms import TermStore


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


class Lookup:
    def __init__(self, ids: IdStore, terms: TermStore, places: Places, marks: MarkStore) -> None:
        self.ids = ids
        self.terms = terms
        self.places = places
        self.marks = marks

    def read_entity(self, entity: EntityId) -> Found:
        self.ids.check_entity(entity)
        target = self.terms.follow_redirects(entity)
        return Found(
            id=target,
            redirected_from=None if target == entity else entity,
            label=self.terms.read_label(target),
            description=self.terms.read_description(target),
            aliases=self.terms.list_aliases(target),
        )

    def find_mentions(self, entity: EntityId) -> list[FoundMention]:
        self.ids.check_entity(entity)
        target = self.terms.follow_redirects(entity)
        rows = self.marks.list_mentions(target)
        paths = {
            file: str(self.places.find_path(file) or self.terms.read_label(file) or file)
            for file in {each.file for each in rows}
        }
        return [
            FoundMention(
                asked=entity, entity=target, item=each.item, path=paths[each.file], quote=each.quote, line=each.line
            )
            for each in rows
        ]
