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
from agent_skills_mcp.atlas.places import list_file_versions
from agent_skills_mcp.atlas.reading import State, read_current_file
from agent_skills_mcp.atlas.records import Closed, EntityId


class CurrentFile(Closed):
    entity: EntityId
    version: str
    path: Path
    text: str


def find_passage(connection: Connection, chunks: list[Chunk]) -> Passage | None:
    versions = dict(list_file_versions(connection))
    seen: dict[EntityId, tuple[Path | None, str | State]] = {}
    for chunk in chunks:
        if versions.get(chunk.file) != chunk.version:
            continue
        if chunk.file not in seen:
            seen[chunk.file] = read_current_file(connection, chunk.file, chunk.version)
        match seen[chunk.file]:
            case (Path() as path, str(whole)):
                return build_passage(chunk, path, whole)
            case _:
                continue
    return None


def find_uncut_file(connection: Connection) -> CurrentFile | None:
    cut = list_cut_versions(connection)
    for file, version in list_file_versions(connection):
        if (file, version) in cut:
            continue
        match read_current_file(connection, file, version):
            case (Path() as path, str(whole)) if whole:
                return CurrentFile(entity=file, version=version, path=path, text=whole)
            case _:
                continue
    return None


def read_held_range(connection: Connection, leased: str, now: datetime) -> Held:
    lease = read_lease(connection, leased)
    if lease.until <= now.timestamp():
        raise LeaseEnded(leased, now.timestamp() - lease.until)
    match read_current_file(connection, lease.chunk.file, lease.chunk.version):
        case (Path() as path, str(whole)):
            return Held(lease=lease.number, passage=build_passage(lease.chunk, path, whole))
        case (path, State.MISSING):
            raise FileMissing(path, leased)
        case (path, State.UNREADABLE):
            raise FileUnreadable(path, leased)
        case (path, _):
            raise FileChanged(path, leased)
