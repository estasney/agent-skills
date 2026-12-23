import sqlite3

from agent_skills_mcp.atlas.log import Log
from agent_skills_mcp.atlas.marks import ItemRef, MarkStore
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text
from agent_skills_mcp.atlas.terms import TermStore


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


class NoLine(LookupError):
    def __init__(self, missing: list[tuple[EntityId, str, str]]) -> None:
        super().__init__(missing)
        self.missing = missing


def collect_mentions(found: list[tuple[list[Mentioned], list[tuple[EntityId, str, str]]]]) -> list[Mentioned]:
    if missing := [each for _, lost in found for each in lost]:
        raise NoLine(missing)
    return [each for rows_of, _ in found for each in rows_of]


class Lookup:
    def __init__(
        self, connection: sqlite3.Connection, log: Log, terms: TermStore, places: Places, marks: MarkStore
    ) -> None:
        self.connection = connection
        self.log = log
        self.terms = terms
        self.places = places
        self.marks = marks

    def read_entity(self, entity: EntityId) -> Found:
        self.log.check_entity(entity)
        target = self.terms.follow_redirects(entity)
        return Found(
            id=target,
            redirected_from=None if target == entity else entity,
            label=self.terms.read_label(target),
            description=self.terms.read_description(target),
            aliases=self.terms.list_aliases(target),
        )

    def find_mentions(self, entity: EntityId) -> tuple[list[Mentioned], list[tuple[EntityId, str, str]]]:
        self.log.check_entity(entity)
        target = self.terms.follow_redirects(entity)
        places: dict[str, str] = {}
        found: list[Mentioned] = []
        missing: list[tuple[EntityId, str, str]] = []
        for annotation, item, file, version, start, stored, quote in fetch_rows(
            self.connection,
            "SELECT a.id, (SELECT i.id FROM mention n JOIN item i ON i.id = n.item JOIN lease l ON l.id = i.range "
            "JOIN stage_commit s ON s.chunk = l.chunk AND s.stage = 'mark' AND s.lease = l.id WHERE n.annotation = a.id), "
            "a.file, a.version, a.start, a.line, a.exact FROM entity_mention m "
            "JOIN annotation a ON a.id = m.annotation "
            "WHERE m.entity = ? ORDER BY CAST(substr(a.file, 2) AS INTEGER), a.start, a.stop, a.id",
            target,
        ):
            held = require_text(file)
            if held not in places:
                places[held] = str(self.places.find_path(held) or self.terms.read_label(held) or held)
            line = (
                stored
                if stored is not None
                else self.marks.restore_line(
                    require_number(annotation), held, require_text(version), require_number(start)
                )
            )
            if line is None:
                missing.append((entity, places[held], require_text(quote)))
                continue
            found.append(
                Mentioned(
                    entity=target,
                    redirected_from=None if target == entity else entity,
                    item=f"M{require_number(item)}",
                    file=places[held],
                    line=require_number(line),
                    quote=require_text(quote),
                )
            )
        return found, missing
