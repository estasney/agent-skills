import hashlib
import os
import stat
from enum import Enum
from pathlib import Path

from sqlalchemy import Connection, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each, require_value
from agent_skills_mcp.atlas.disk import list_shadowed
from agent_skills_mcp.atlas.queries.files import build_current_files_select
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
    path: Path
    listed_as_text: bool


def list_current_files(connection: Connection) -> list[StoredFile]:
    return [
        StoredFile(
            entity=entity,
            version=version,
            path=Path(require_value(label, "label", entity)),
            listed_as_text=bool(require_value(text, "listed_text", entity)),
        )
        for entity, version, label, text, _ in connection.execute(build_current_files_select()).all()
    ]


def drop_shadowed(files: list[StoredFile]) -> list[StoredFile]:
    shadowed = list_shadowed([each.path for each in files])
    return [each for each in files if each.path not in shadowed] if shadowed else files


def read_stored_file(connection: Connection, file: EntityId, version: str) -> StoredFile:
    label, text = connection.execute(
        select(orm.Label.label, orm.ListedText.text)
        .join(orm.ListedText, orm.ListedText.file == orm.Label.entity)
        .where(orm.Label.entity == file, orm.ListedText.version == version)
    ).one()
    return StoredFile(entity=file, version=version, path=Path(label), listed_as_text=bool(text))


def read_current_file(file: StoredFile) -> str | State:
    if not file.listed_as_text:
        return State.NOT_TEXT
    try:
        if not stat.S_ISREG(file.path.lstat().st_mode):
            return State.CHANGED
        found = file.path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return State.MISSING
    except OSError:
        return State.UNREADABLE
    if hashlib.sha256(found).hexdigest() != file.version:
        return State.CHANGED
    return found.decode("utf-8")
