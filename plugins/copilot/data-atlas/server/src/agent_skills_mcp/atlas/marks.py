import sqlite3
from pathlib import Path
from typing import Annotated

from pydantic import StringConstraints

from agent_skills_mcp.atlas.chunks import Chunk, Held
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.reading import FileReader, find_line_number
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text

ItemRef = Annotated[str, StringConstraints(pattern=r"^M[1-9][0-9]*$")]


class Marked(Closed):
    number: int
    name: str
    annotations: list[int]
    quotes: list[str]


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


class MarkStore:
    def __init__(self, connection: sqlite3.Connection, reader: FileReader) -> None:
        self.connection = connection
        self.reader = reader

    def prepare_tables(self) -> None:
        for table in (
            "CREATE TABLE IF NOT EXISTS annotation (id INTEGER PRIMARY KEY, file TEXT NOT NULL, version TEXT NOT NULL, "
            "start INTEGER NOT NULL, stop INTEGER NOT NULL, line INTEGER NOT NULL, exact TEXT NOT NULL, "
            "UNIQUE (file, version, start, stop)) STRICT",
            "CREATE TABLE IF NOT EXISTS item (id INTEGER PRIMARY KEY AUTOINCREMENT, range INTEGER NOT NULL, "
            "name TEXT NOT NULL, UNIQUE (range, name)) STRICT",
            "CREATE TABLE IF NOT EXISTS mention (item INTEGER NOT NULL REFERENCES item (id), "
            "annotation INTEGER NOT NULL REFERENCES annotation (id), PRIMARY KEY (item, annotation)) STRICT",
            "CREATE INDEX IF NOT EXISTS mention_annotation ON mention (annotation)",
        ):
            self.connection.execute(table)
        if "line" not in {
            require_text(found[1]) for found in fetch_rows(self.connection, "PRAGMA table_info(annotation)")
        }:
            self.add_line_column()

    def add_line_column(self) -> None:
        self.connection.execute("ALTER TABLE annotation ADD COLUMN line INTEGER")
        for file, version in fetch_rows(self.connection, "SELECT DISTINCT file, version FROM annotation"):
            match self.reader.read_current_file(require_text(file), require_text(version)):
                case (Path(), str(whole)):
                    self.connection.executemany(
                        "UPDATE annotation SET line = ? WHERE id = ?",
                        [
                            (find_line_number(whole, require_number(start)), require_number(annotation))
                            for annotation, start in fetch_rows(
                                self.connection,
                                "SELECT id, start FROM annotation WHERE file = ? AND version = ?",
                                require_text(file),
                                require_text(version),
                            )
                        ],
                    )
                case _:
                    continue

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
            before = found.get(key) or Marked(number=key, name=require_text(name), annotations=[], quotes=[])
            found[key] = before.model_copy(
                update={
                    "annotations": [*before.annotations, require_number(annotation)],
                    "quotes": sorted({*before.quotes, require_text(quote)}),
                }
            )
        return list(found.values())

    def store_mark(self, now: Held, start: int, end: int) -> str:
        chunk = now.passage.chunk
        quote = now.passage.text[start - chunk.start : end - chunk.start]
        line = now.passage.line + now.passage.text.count("\n", 0, start - chunk.start)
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
        self.connection.execute("INSERT OR IGNORE INTO item (range, name) VALUES (?, ?)", (now.lease, name))
        item = self.read_item_id(now.lease, name)
        self.connection.execute("INSERT OR IGNORE INTO mention VALUES (?, ?)", (item, annotation))
        return name

    def read_item_id(self, lease: int, name: str) -> int:
        return self.read_one_id("SELECT id FROM item WHERE range = ? AND name = ?", lease, name)

    def read_one_id(self, query: str, *args: str | int) -> int:
        match fetch_rows(self.connection, query, *args):
            case [(int(found),)]:
                return found
            case found:
                raise LookupError(f"{len(found)} rows for {query}")

    def read_finished_item(self, name: str) -> Marked:
        match fetch_rows(
            self.connection,
            "SELECT i.id, i.name, m.chunk, r.chunk FROM item i JOIN lease l ON l.id = i.range "
            "LEFT JOIN stage_commit m ON m.chunk = l.chunk AND m.stage = 'mark' AND m.lease = l.id "
            "LEFT JOIN stage_commit r ON r.chunk = l.chunk AND r.stage = 'resolve' WHERE i.id = ?",
            name.removeprefix("M"),
        ):
            case []:
                raise NoItem(name)
            case [(_, _, None, _)]:
                raise NotCommitted(name)
            case [(_, _, _, None)]:
                raise NotFinished(name)
            case [(int(item_number), str(spelled), _, _)]:
                found = fetch_rows(
                    self.connection,
                    "SELECT a.id, a.exact FROM mention m JOIN annotation a ON a.id = m.annotation "
                    "WHERE m.item = ? ORDER BY a.start, a.stop",
                    item_number,
                )
                return Marked(
                    number=item_number,
                    name=spelled,
                    annotations=[require_number(annotation) for annotation, _ in found],
                    quotes=sorted({require_text(quote) for _, quote in found}),
                )
            case other:
                raise TypeError(other)

    def restore_line(self, annotation: int, file: EntityId, version: str, start: int) -> int | None:
        match self.reader.read_current_file(file, version):
            case (Path(), str(whole)):
                line = find_line_number(whole, start)
                self.connection.execute("UPDATE annotation SET line = ? WHERE id = ?", (line, annotation))
                return line
            case _:
                return None

    def read_quotes(self, item: int) -> list[str]:
        return sorted(
            require_text(quote)
            for (quote,) in fetch_rows(
                self.connection,
                "SELECT DISTINCT a.exact FROM mention m JOIN annotation a ON a.id = m.annotation WHERE m.item = ?",
                item,
            )
        )
