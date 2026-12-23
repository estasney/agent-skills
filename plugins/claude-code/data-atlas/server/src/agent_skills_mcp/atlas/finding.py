from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection

from agent_skills_mcp.atlas.chunks import (
    Chunk,
    FileChanged,
    FileMissing,
    FileUnreadable,
    Held,
    LeaseEnded,
    Passage,
    build_passage,
    list_cut_versions,
    read_lease,
)
from agent_skills_mcp.atlas.reading import State, list_stored_files, read_current_file
from agent_skills_mcp.atlas.records import Closed, EntityId


class CurrentFile(Closed):
    entity: EntityId
    version: str
    path: Path
    text: str


def find_passage(connection: Connection, chunks: list[Chunk], versions: dict[EntityId, str]) -> Passage | None:
    current = [each for each in chunks if versions.get(each.file) == each.version]
    stored = {
        each.entity: each
        for each in list_stored_files(connection, list(dict.fromkeys((each.file, each.version) for each in current)))
    }
    seen: dict[EntityId, str | State] = {}
    for chunk in current:
        if chunk.file not in seen:
            seen[chunk.file] = read_current_file(stored[chunk.file])
        match stored[chunk.file].path, seen[chunk.file]:
            case Path() as path, str(whole):
                return build_passage(chunk, path, whole)
            case _:
                continue
    return None


def find_uncut_file(connection: Connection, versions: dict[EntityId, str]) -> CurrentFile | None:
    cut = list_cut_versions(connection)
    for file in list_stored_files(connection, [each for each in versions.items() if each not in cut]):
        match file.path, read_current_file(file):
            case Path() as path, str(whole) if whole:
                return CurrentFile(entity=file.entity, version=file.version, path=path, text=whole)
            case _:
                continue
    return None


def read_held_range(connection: Connection, leased: str, now: datetime) -> Held:
    lease = read_lease(connection, leased)
    if lease.until <= now.timestamp():
        raise LeaseEnded(leased, now.timestamp() - lease.until)
    [stored] = list_stored_files(connection, [(lease.chunk.file, lease.chunk.version)])
    match stored.path, read_current_file(stored):
        case Path() as path, str(whole):
            return Held(lease=lease.number, passage=build_passage(lease.chunk, path, whole))
        case path, State.MISSING:
            raise FileMissing(path, leased)
        case path, State.UNREADABLE:
            raise FileUnreadable(path, leased)
        case path, _:
            raise FileChanged(path, leased)
