"""
Keeps the derived index of an atlas directory up to date with its JSON Lines files.

Each sync loads only the lines appended since the last sync. It runs inside an immediate transaction on the
index, so processes that sync at the same time load each line once. A file that no longer starts with the
bytes that were loaded, a missing file, or an index of an older schema causes a full rebuild.
"""

import hashlib
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from pydantic import BaseModel

from agent_skills_mcp.atlas.files import AtlasFiles, RecordFolder, parse_lines, work_directory
from agent_skills_mcp.atlas.index import add_claims, add_readings, add_verdicts, create_index, index_is_current
from agent_skills_mcp.atlas.units import numbered_lines


@dataclass(frozen=True)
class Mark:
    """How far the index has loaded one file. The last loaded line spans `tail_start` to `loaded_bytes`."""

    loaded_bytes: int
    loaded_lines: int
    tail_start: int
    tail_hash: str

    @classmethod
    def start(cls) -> Self:
        return cls(loaded_bytes=0, loaded_lines=0, tail_start=0, tail_hash=hashlib.sha256(b"").hexdigest())


@dataclass(frozen=True)
class Appended:
    """The complete lines after a mark. A last line without its newline is still being written and waits."""

    lines: tuple[str, ...]
    first_number: int
    mark: Mark


def mark_holds(mark: Mark, from_tail: bytes) -> bool:
    """`from_tail` is the file from `mark.tail_start` on. The mark holds if the file still has the loaded tail."""
    tail = from_tail[: mark.loaded_bytes - mark.tail_start]
    return len(tail) == mark.loaded_bytes - mark.tail_start and hashlib.sha256(tail).hexdigest() == mark.tail_hash


def appended_after(mark: Mark, unread: bytes) -> Appended:
    """`unread` is the file from `mark.loaded_bytes` on."""
    complete = unread[: unread.rfind(b"\n") + 1]
    if not complete:
        return Appended(lines=(), first_number=mark.loaded_lines + 1, mark=mark)
    # A line feed byte is never part of a longer UTF-8 sequence, so the complete lines decode on their own.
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


def stored_marks(connection: sqlite3.Connection) -> dict[str, Mark]:
    rows = connection.execute(
        "select path, loaded_bytes, loaded_lines, tail_start, tail_hash from source_file"
    ).fetchall()
    return {
        path: Mark(loaded_bytes=loaded_bytes, loaded_lines=loaded_lines, tail_start=tail_start, tail_hash=tail_hash)
        for path, loaded_bytes, loaded_lines, tail_start, tail_hash in rows
    }


def marks_hold(root: Path, marks: dict[str, Mark]) -> bool:
    return all(
        (root / path).is_file() and mark_holds(mark, read_from(root / path, mark.tail_start))
        for path, mark in marks.items()
    )


def clear_index(connection: sqlite3.Connection) -> None:
    objects = connection.execute(
        "select type, name from sqlite_schema where type in ('view', 'table') and name not like 'sqlite_%'"
    ).fetchall()
    for kind, name in sorted(objects, key=lambda item: item[0] != "view"):
        connection.execute(f'drop {kind} "{name}"')


def load_folder[R: BaseModel](
    connection: sqlite3.Connection, root: Path, folder: RecordFolder[R], marks: dict[str, Mark]
) -> list[R]:
    """Parse the lines appended to each file of the folder and move the marks past them."""
    records: list[R] = []
    for path in folder.paths():
        relative = path.relative_to(root).as_posix()
        mark = marks.get(relative, Mark.start())
        appended = appended_after(mark, read_from(path, mark.loaded_bytes))
        records.extend(parse_lines(path, appended.lines, appended.first_number, folder.adapter))
        if appended.mark != mark:
            connection.execute(
                "insert or replace into source_file values (?, ?, ?, ?, ?)",
                (
                    relative,
                    appended.mark.loaded_bytes,
                    appended.mark.loaded_lines,
                    appended.mark.tail_start,
                    appended.mark.tail_hash,
                ),
            )
    return records


def sync_index(connection: sqlite3.Connection, root: Path) -> None:
    """The connection must be in autocommit mode, so that this function controls the transaction."""
    files = AtlasFiles(root)
    connection.execute("begin immediate")
    try:
        marks = stored_marks(connection) if index_is_current(connection) else None
        if marks is None or not marks_hold(root, marks):
            clear_index(connection)
            create_index(connection)
            marks = {}
        add_claims(connection, load_folder(connection, root, files.claims, marks))
        add_verdicts(connection, load_folder(connection, root, files.verdicts, marks))
        add_readings(connection, load_folder(connection, root, files.readings, marks))
        connection.execute("commit")
    finally:
        if connection.in_transaction:
            connection.execute("rollback")


@contextmanager
def synced_index(root: Path) -> Generator[sqlite3.Connection]:
    """A connection to the index of the atlas directory, synced with its files. It closes when the block ends."""
    # A full rebuild of a large atlas can hold the lock for a long time, and other processes wait for it.
    connection = sqlite3.connect(work_directory(root) / "index.sqlite", timeout=300, autocommit=True)
    try:
        sync_index(connection, root)
        yield connection
    finally:
        connection.close()
