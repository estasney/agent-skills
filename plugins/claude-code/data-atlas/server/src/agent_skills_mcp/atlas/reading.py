import hashlib
import os
import sqlite3
from enum import Enum
from pathlib import Path

from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.records import EntityId
from agent_skills_mcp.atlas.rows import fetch_rows


class State(Enum):
    MISSING = "missing"
    CHANGED = "changed"
    NOT_TEXT = "not text"


def find_line_number(whole: str, offset: int) -> int:
    return whole.count("\n", 0, offset) + 1


def read_content(path: Path) -> bytes:
    match path.is_symlink():
        case True:
            return os.fsencode(os.readlink(path))
        case False:
            return path.read_bytes()


def is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def is_text(path: Path, data: bytes) -> bool:
    return not path.is_symlink() and is_utf8(data)


class FileReader:
    def __init__(self, connection: sqlite3.Connection, places: Places) -> None:
        self.connection = connection
        self.places = places

    def prepare_tables(self) -> None:
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS listed_text (file TEXT NOT NULL, version TEXT NOT NULL, "
            "text INTEGER NOT NULL CHECK (text IN (0, 1)), PRIMARY KEY (file, version)) STRICT"
        )

    def record_text(self, root: Path, files: list[tuple[EntityId, str, bytes]]) -> None:
        self.prepare_tables()
        self.connection.executemany(
            "INSERT OR REPLACE INTO listed_text VALUES (?, ?, ?)",
            [
                (entity, hashlib.sha256(data).hexdigest(), int(is_text(root / entry, data)))
                for entity, entry, data in files
            ],
        )

    def was_listed_as_text(self, file: EntityId, version: str) -> bool | None:
        match fetch_rows(self.connection, "SELECT text FROM listed_text WHERE file = ? AND version = ?", file, version):
            case [(found,)]:
                return bool(found)
            case _:
                return None

    def read_current_file(self, file: EntityId, version: str) -> tuple[Path | None, str | State]:
        path = self.places.find_path(file)
        listed = self.was_listed_as_text(file, version)
        if listed is False:
            return path, State.NOT_TEXT
        if path is None or (not path.exists() and not path.is_symlink()):
            return path, State.MISSING
        if path.is_symlink():
            return path, State.NOT_TEXT if listed is None else State.CHANGED
        if not path.is_file():
            return path, State.CHANGED
        found = path.read_bytes()
        if hashlib.sha256(found).hexdigest() != version:
            return path, State.CHANGED
        if listed is None:
            listed = is_utf8(found)
            self.connection.execute("INSERT OR IGNORE INTO listed_text VALUES (?, ?, ?)", (file, version, int(listed)))
            if not listed:
                return path, State.NOT_TEXT
        return path, found.decode("utf-8")
