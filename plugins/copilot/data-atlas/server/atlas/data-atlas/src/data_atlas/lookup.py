import sqlite3

from data_atlas.log import Log
from data_atlas.marks import ItemRef, MarkStore
from data_atlas.places import Places
from data_atlas.records import Closed, EntityId
from data_atlas.rows import number, rows, text
from data_atlas.terms import TermStore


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


def check_lines(found: list[tuple[list[Mentioned], list[tuple[EntityId, str, str]]]]) -> list[Mentioned]:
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

    def found(self, entity: EntityId) -> Found:
        self.log.known(entity)
        target = self.terms.target(entity)
        return Found(
            id=target,
            redirected_from=None if target == entity else entity,
            label=self.terms.label(target),
            description=self.terms.description(target),
            aliases=self.terms.aliases(target),
        )

    def where(self, entity: EntityId) -> tuple[list[Mentioned], list[tuple[EntityId, str, str]]]:
        self.log.known(entity)
        target = self.terms.target(entity)
        places: dict[str, str] = {}
        found: list[Mentioned] = []
        missing: list[tuple[EntityId, str, str]] = []
        for annotation, item, file, version, start, stored, quote in rows(
            self.connection,
            "SELECT a.id, (SELECT i.id FROM mention n JOIN item i ON i.id = n.item JOIN lease l ON l.id = i.range "
            "JOIN stage_commit s ON s.chunk = l.chunk AND s.stage = 'mark' AND s.lease = l.id WHERE n.annotation = a.id), "
            "a.file, a.version, a.start, a.line, a.exact FROM entity_mention m "
            "JOIN annotation a ON a.id = m.annotation "
            "WHERE m.entity = ? ORDER BY CAST(substr(a.file, 2) AS INTEGER), a.start, a.stop, a.id",
            target,
        ):
            held = text(file)
            if held not in places:
                places[held] = str(self.places.place(held) or self.terms.label(held) or held)
            line = (
                stored
                if stored is not None
                else self.marks.restored(number(annotation), held, text(version), number(start))
            )
            if line is None:
                missing.append((entity, places[held], text(quote)))
                continue
            found.append(
                Mentioned(
                    entity=target,
                    redirected_from=None if target == entity else entity,
                    item=f"M{number(item)}",
                    file=places[held],
                    line=number(line),
                    quote=text(quote),
                )
            )
        return found, missing
