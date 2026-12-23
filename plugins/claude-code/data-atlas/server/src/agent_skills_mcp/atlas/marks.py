import sqlite3
from typing import Annotated

from pydantic import StringConstraints

from agent_skills_mcp.atlas.chunks import Chunk, Held
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text

ItemRef = Annotated[str, StringConstraints(pattern=r"^M[1-9][0-9]*$")]


class Marked(Closed):
    id: ItemRef
    number: int
    name: str
    annotations: list[int]
    quotes: list[str]


class Unlined(Closed):
    annotation: int
    file: EntityId
    version: str
    start: int


class MentionRow(Closed):
    item: ItemRef
    file: EntityId
    quote: str
    line: int | None


class AnnotatedMention(Closed):
    annotation: int
    entity: EntityId
    file: EntityId
    start: int
    end: int
    exact: str


class NoItem(LookupError):
    def __init__(self, item: str) -> None:
        super().__init__(item)
        self.item = item


class NotCommitted(ValueError):
    def __init__(self, item: str) -> None:
        super().__init__(item)
        self.item = item


class NotFinished(ValueError):
    def __init__(self, item: str) -> None:
        super().__init__(item)
        self.item = item


def format_item_id(number: int) -> ItemRef:
    return f"M{number}"


class MarkStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS annotation (
        id INTEGER PRIMARY KEY,
        file TEXT NOT NULL,
        version TEXT NOT NULL,
        start INTEGER NOT NULL,
        stop INTEGER NOT NULL,
        line INTEGER NOT NULL,
        exact TEXT NOT NULL,
        UNIQUE (file, version, start, stop)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS item (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        range INTEGER NOT NULL,
        name TEXT NOT NULL,
        UNIQUE (range, name)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS mention (
        item INTEGER NOT NULL REFERENCES item (id),
        annotation INTEGER NOT NULL REFERENCES annotation (id),
        PRIMARY KEY (item, annotation)
    ) STRICT;
    CREATE INDEX IF NOT EXISTS mention_annotation ON mention (annotation);
    """

    def list_unlined(self, entity: EntityId) -> list[Unlined]:
        return [
            Unlined(
                annotation=require_number(annotation),
                file=require_text(file),
                version=require_text(version),
                start=require_number(start),
            )
            for annotation, file, version, start in fetch_rows(
                self.connection,
                "SELECT a.id, a.file, a.version, a.start FROM entity_mention m "
                "JOIN annotation a ON a.id = m.annotation WHERE m.entity = ? AND a.line IS NULL ORDER BY a.id",
                entity,
            )
        ]

    def save_lines(self, lines: dict[int, int]) -> None:
        self.connection.executemany(
            "UPDATE annotation SET line = ? WHERE id = ?", [(line, annotation) for annotation, line in lines.items()]
        )

    def read_chunk_items(self, chunk: Chunk) -> list[Marked]:
        found: dict[int, Marked] = {}
        for item_number, name, annotation, quote in fetch_rows(
            self.connection,
            "SELECT i.id, i.name, a.id, a.exact FROM stage_commit s JOIN item i ON i.range = s.lease "
            "JOIN mention m ON m.item = i.id JOIN annotation a ON a.id = m.annotation "
            "WHERE s.chunk = ? AND s.stage = 'mark' ORDER BY i.id, a.start, a.stop",
            chunk.id,
        ):
            key = require_number(item_number)
            before = found.get(key) or Marked(
                id=format_item_id(key), number=key, name=require_text(name), annotations=[], quotes=[]
            )
            found[key] = before.model_copy(
                update={
                    "annotations": [*before.annotations, require_number(annotation)],
                    "quotes": sorted({*before.quotes, require_text(quote)}),
                }
            )
        return list(found.values())

    def store_mark(self, held: Held, start: int, end: int) -> int:
        chunk = held.passage.chunk
        quote = held.passage.text[start - chunk.start : end - chunk.start]
        line = held.passage.line + held.passage.text.count("\n", 0, start - chunk.start)
        self.connection.execute(
            "INSERT OR IGNORE INTO annotation (file, version, start, stop, line, exact) VALUES (?, ?, ?, ?, ?, ?)",
            (chunk.file, chunk.version, start, end, line, quote),
        )
        annotation = self.read_one_id(
            "SELECT id FROM annotation WHERE file = ? AND version = ? AND start = ? AND stop = ?",
            chunk.file,
            chunk.version,
            start,
            end,
        )
        name = normalize(quote)
        self.connection.execute("INSERT OR IGNORE INTO item (range, name) VALUES (?, ?)", (held.lease, name))
        item = self.read_one_id("SELECT id FROM item WHERE range = ? AND name = ?", held.lease, name)
        self.connection.execute("INSERT OR IGNORE INTO mention VALUES (?, ?)", (item, annotation))
        return item

    def read_one_id(self, query: str, *args: str | int) -> int:
        match fetch_rows(self.connection, query, *args):
            case [(int(found),)]:
                return found
            case found:
                raise LookupError(f"{len(found)} rows for {query}")

    def read_item(self, number: int) -> Marked:
        rows = fetch_rows(
            self.connection,
            "SELECT i.name, a.id, a.exact FROM item i JOIN mention m ON m.item = i.id "
            "JOIN annotation a ON a.id = m.annotation WHERE i.id = ? ORDER BY a.start, a.stop",
            number,
        )
        return Marked(
            id=format_item_id(number),
            number=number,
            name=require_text(rows[0][0]),
            annotations=[require_number(annotation) for _, annotation, _ in rows],
            quotes=sorted({require_text(quote) for _, _, quote in rows}),
        )

    def read_finished_item(self, item: ItemRef) -> Marked:
        match fetch_rows(
            self.connection,
            "SELECT i.id, m.chunk, r.chunk FROM item i JOIN lease l ON l.id = i.range "
            "LEFT JOIN stage_commit m ON m.chunk = l.chunk AND m.stage = 'mark' AND m.lease = l.id "
            "LEFT JOIN stage_commit r ON r.chunk = l.chunk AND r.stage = 'resolve' WHERE i.id = ?",
            item.removeprefix("M"),
        ):
            case []:
                raise NoItem(item)
            case [(_, None, _)]:
                raise NotCommitted(item)
            case [(_, _, None)]:
                raise NotFinished(item)
            case [(int(number), _, _)]:
                return self.read_item(number)
            case other:
                raise TypeError(other)

    def list_mentions(self, entity: EntityId) -> list[MentionRow]:
        return [
            MentionRow(
                item=format_item_id(require_number(item)),
                file=require_text(file),
                quote=require_text(quote),
                line=None if line is None else require_number(line),
            )
            for item, file, quote, line in fetch_rows(
                self.connection,
                "SELECT (SELECT i.id FROM mention n JOIN item i ON i.id = n.item JOIN lease l ON l.id = i.range "
                "JOIN stage_commit s ON s.chunk = l.chunk AND s.stage = 'mark' AND s.lease = l.id "
                "WHERE n.annotation = a.id), a.file, a.exact, a.line FROM entity_mention m "
                "JOIN annotation a ON a.id = m.annotation "
                "WHERE m.entity = ? ORDER BY CAST(substr(a.file, 2) AS INTEGER), a.start, a.stop, a.id",
                entity,
            )
        ]

    def list_annotated(self) -> list[AnnotatedMention]:
        return [
            AnnotatedMention(
                annotation=require_number(annotation),
                entity=require_text(entity),
                file=require_text(file),
                start=require_number(start),
                end=require_number(end),
                exact=require_text(exact),
            )
            for annotation, entity, file, start, end, exact in fetch_rows(
                self.connection,
                "SELECT m.annotation, m.entity, a.file, a.start, a.stop, a.exact FROM entity_mention m "
                "JOIN annotation a ON a.id = m.annotation ORDER BY m.annotation",
            )
        ]
