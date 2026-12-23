import hashlib
import os
import stat
from enum import Enum
from functools import cache
from pathlib import Path

from sqlalchemy import Connection, Select, bindparam, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.places import find_path
from agent_skills_mcp.atlas.records import Closed, EntityId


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


def record_text(connection: Connection, root: Path, files: list[SurveyedFile]) -> None:
    execute_each(
        connection,
        insert(orm.ListedText).prefix_with("OR REPLACE"),
        [
            {
                "file": each.entity,
                "version": hashlib.sha256(each.data).hexdigest(),
                "text": int(is_text(root / each.entry, each.data)),
            }
            for each in files
        ],
    )


@cache
def build_listed_select() -> Select[int]:
    return select(orm.ListedText.text).where(
        orm.ListedText.file == bindparam("file"), orm.ListedText.version == bindparam("version")
    )


def was_listed_as_text(connection: Connection, file: EntityId, version: str) -> bool | None:
    match connection.scalar(build_listed_select(), {"file": file, "version": version}):
        case None:
            return None
        case found:
            return bool(found)


def read_current_file(connection: Connection, file: EntityId, version: str) -> tuple[Path | None, str | State]:
    path = find_path(connection, file)
    listed = was_listed_as_text(connection, file, version)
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
