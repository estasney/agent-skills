import hashlib
import os
import sqlite3
import stat
from enum import Enum
from pathlib import Path

from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows


class State(Enum):
    MISSING = "missing"
    CHANGED = "changed"
    NOT_TEXT = "not text"
    UNREADABLE = "unreadable"


class Contents(Closed):
    read: dict[str, bytes]
    unopened: list[str]


def find_line_number(whole: str, offset: int) -> int:
    return whole.count("\n", 0, offset) + 1


def read_content(path: Path) -> bytes:
    match path.is_symlink():
        case True:
            return os.fsencode(os.readlink(path))
        case False:
            return path.read_bytes()


def read_contents(root: Path, entries: list[str]) -> Contents:
    read: dict[str, bytes] = {}
    unopened: list[str] = []
    for entry in entries:
        try:
            read[entry] = read_content(root / entry)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            unopened.append(entry)
    return Contents(read=read, unopened=unopened)


def is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def is_text(path: Path, data: bytes) -> bool:
    return not path.is_symlink() and is_utf8(data)


class SurveyedFile(Closed):
    entity: EntityId
    entry: str
    data: bytes


class FileReader:
    def __init__(self, connection: sqlite3.Connection, places: Places) -> None:
        self.connection = connection
        self.places = places

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS listed_text (
        file TEXT NOT NULL,
        version TEXT NOT NULL,
        text INTEGER NOT NULL CHECK (text IN (0, 1)),
        PRIMARY KEY (file, version)
    ) STRICT;
    """

    def record_text(self, root: Path, files: list[SurveyedFile]) -> None:
        self.connection.executemany(
            "INSERT OR REPLACE INTO listed_text VALUES (?, ?, ?)",
            [
                (each.entity, hashlib.sha256(each.data).hexdigest(), int(is_text(root / each.entry, each.data)))
                for each in files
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
        if path is None:
            return path, State.MISSING
        try:
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                return path, State.NOT_TEXT if listed is None else State.CHANGED
            if not stat.S_ISREG(mode):
                return path, State.CHANGED
            found = path.read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            return path, State.MISSING
        except OSError:
            return path, State.UNREADABLE
        if hashlib.sha256(found).hexdigest() != version:
            return path, State.CHANGED
        if listed is None and not is_utf8(found):
            return path, State.NOT_TEXT
        return path, found.decode("utf-8")
