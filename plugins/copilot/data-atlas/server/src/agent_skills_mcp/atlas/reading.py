import hashlib
import os
import stat
from collections.abc import Collection
from enum import Enum
from functools import cache
from pathlib import Path

from sqlalchemy import Connection, Select, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.places import find_paths
from agent_skills_mcp.atlas.queries.sets import build_set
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


class StoredFile(Closed):
    entity: EntityId
    version: str
    path: Path | None
    listed: bool | None


@cache
def build_listed_select() -> Select[str, str, int]:
    return select(orm.ListedText.file, orm.ListedText.version, orm.ListedText.text).where(
        orm.ListedText.file.in_(build_set("files", str))
    )


def list_stored_files(connection: Connection, versions: Collection[tuple[EntityId, str]]) -> list[StoredFile]:
    files = list({file for file, _ in versions})
    paths = find_paths(connection, files)
    listed = {
        (file, version): bool(text)
        for file, version, text in connection.execute(build_listed_select(), {"files": files})
    }
    return [
        StoredFile(entity=file, version=version, path=paths.get(file), listed=listed.get((file, version)))
        for file, version in versions
    ]


def read_current_file(file: StoredFile) -> str | State:
    if file.listed is False:
        return State.NOT_TEXT
    if file.path is None:
        return State.MISSING
    try:
        mode = file.path.lstat().st_mode
        if stat.S_ISLNK(mode):
            return State.NOT_TEXT if file.listed is None else State.CHANGED
        if not stat.S_ISREG(mode):
            return State.CHANGED
        found = file.path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return State.MISSING
    except OSError:
        return State.UNREADABLE
    if hashlib.sha256(found).hexdigest() != file.version:
        return State.CHANGED
    if file.listed is None and not is_utf8(found):
        return State.NOT_TEXT
    return found.decode("utf-8")
