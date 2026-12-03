"""Sync index from JSON Lines. Append only. Rebuild on mismatch."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from pydantic import BaseModel
from sqlalchemy import Connection, Insert, delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import AtlasDatabase
from agent_skills_mcp.atlas.files import AtlasFiles, RecordFolder, parse_lines
from agent_skills_mcp.atlas.index import build_index
from agent_skills_mcp.atlas.units import numbered_lines


@dataclass(frozen=True)
class Mark:
    """Load mark of one file."""

    loaded_bytes: int
    loaded_lines: int
    tail_start: int
    tail_hash: str

    @classmethod
    def start(cls) -> Self:
        return cls(loaded_bytes=0, loaded_lines=0, tail_start=0, tail_hash=hashlib.sha256(b"").hexdigest())


@dataclass(frozen=True)
class Appended:
    """Complete lines after a mark."""

    lines: tuple[str, ...]
    first_number: int
    mark: Mark


def mark_holds(mark: Mark, from_tail: bytes) -> bool:
    """`from_tail`: file from `mark.tail_start`. True if the tail is unchanged."""
    tail = from_tail[: mark.loaded_bytes - mark.tail_start]
    return len(tail) == mark.loaded_bytes - mark.tail_start and hashlib.sha256(tail).hexdigest() == mark.tail_hash


def appended_after(mark: Mark, unread: bytes) -> Appended:
    """`unread`: file from `mark.loaded_bytes`."""
    complete = unread[: unread.rfind(b"\n") + 1]
    if not complete:
        return Appended(lines=(), first_number=mark.loaded_lines + 1, mark=mark)
    # A line feed byte never occurs inside a UTF-8 sequence.
    lines = tuple(numbered_lines(complete.decode("utf-8")))
    tail_start = complete.rfind(b"\n", 0, len(complete) - 1) + 1
    return Appended(
        lines=lines,
        first_number=mark.loaded_lines + 1,
        mark=Mark(
            loaded_bytes=mark.loaded_bytes + len(complete),
            loaded_lines=mark.loaded_lines + len(lines),
            tail_start=mark.loaded_bytes + tail_start,
            tail_hash=hashlib.sha256(complete[tail_start:]).hexdigest(),
        ),
    )


def read_from(path: Path, offset: int) -> bytes:
    with path.open("rb") as file:
        file.seek(offset)
        return file.read()


def mark_upsert(path: str, mark: Mark) -> Insert:
    """Upsert the mark of `path`."""
    statement = sqlite_insert(orm.SourceFile).values(
        path=path,
        loaded_bytes=mark.loaded_bytes,
        loaded_lines=mark.loaded_lines,
        tail_start=mark.tail_start,
        tail_hash=mark.tail_hash,
    )
    return statement.on_conflict_do_update(
        index_elements=[orm.SourceFile.path],
        set_={
            orm.SourceFile.loaded_bytes: statement.excluded.loaded_bytes,
            orm.SourceFile.loaded_lines: statement.excluded.loaded_lines,
            orm.SourceFile.tail_start: statement.excluded.tail_start,
            orm.SourceFile.tail_hash: statement.excluded.tail_hash,
        },
    )


def stored_marks(connection: Connection) -> dict[str, Mark]:
    rows = connection.execute(
        select(
            orm.SourceFile.path,
            orm.SourceFile.loaded_bytes,
            orm.SourceFile.loaded_lines,
            orm.SourceFile.tail_start,
            orm.SourceFile.tail_hash,
        )
    )
    return {
        path: Mark(loaded_bytes=loaded_bytes, loaded_lines=loaded_lines, tail_start=tail_start, tail_hash=tail_hash)
        for path, loaded_bytes, loaded_lines, tail_start, tail_hash in rows
    }


def marks_hold(root: Path, marks: dict[str, Mark]) -> bool:
    return all(
        (root / path).is_file() and mark_holds(mark, read_from(root / path, mark.tail_start))
        for path, mark in marks.items()
    )


def clear_index(connection: Connection) -> None:
    """Delete every derived row, children first."""
    for table in reversed(orm.derived_tables()):
        connection.execute(delete(table))


def load_folder[R: BaseModel](
    connection: Connection, root: Path, folder: RecordFolder[R], marks: dict[str, Mark]
) -> list[R]:
    """Load appended lines and move the marks."""
    records: list[R] = []
    for path in folder.paths():
        relative = path.relative_to(root).as_posix()
        mark = marks.get(relative, Mark.start())
        appended = appended_after(mark, read_from(path, mark.loaded_bytes))
        records.extend(parse_lines(path, appended.lines, appended.first_number, folder.adapter))
        if appended.mark != mark:
            connection.execute(mark_upsert(relative, appended.mark))
    return records


def sync_index(connection: Connection, root: Path) -> None:
    """Needs an immediate writer transaction."""
    files = AtlasFiles(root)
    marks = stored_marks(connection)
    if not marks or not marks_hold(root, marks):
        clear_index(connection)
        marks = {}
    build_index(
        connection,
        load_folder(connection, root, files.claims, marks),
        load_folder(connection, root, files.verdicts, marks),
        load_folder(connection, root, files.readings, marks),
    )


def index_is_behind(connection: Connection, root: Path) -> bool:
    """A record file is ahead, changed or missing. Read-only."""
    marks = stored_marks(connection)
    files = AtlasFiles(root)
    paths = {
        path.relative_to(root).as_posix(): path
        for folder in (files.claims, files.verdicts, files.readings)
        for path in folder.paths()
    }
    if marks.keys() - paths.keys():
        return True
    for relative, path in paths.items():
        mark = marks.get(relative, Mark.start())
        if path.stat().st_size != mark.loaded_bytes or not mark_holds(mark, read_from(path, mark.tail_start)):
            return True
    return False


def load_new_records(database: AtlasDatabase, root: Path) -> None:
    """Sync only when behind, so a lookup rarely waits."""
    with database.reader.connect() as connection:
        behind = index_is_behind(connection, root)
    if behind:
        with database.writer.begin() as connection:
            sync_index(connection, root)
