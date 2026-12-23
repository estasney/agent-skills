from datetime import datetime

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
from agent_skills_mcp.atlas.reading import State, StoredFile, read_current_file, read_stored_file
from agent_skills_mcp.atlas.records import Closed, EntityId


class CurrentFile(Closed):
    file: StoredFile
    text: str


def find_passage(chunks: list[Chunk], files: list[StoredFile]) -> Passage | None:
    current = {(each.entity, each.version): each for each in files}
    seen: dict[EntityId, str | State] = {}
    for chunk in chunks:
        match current.get((chunk.file, chunk.version)):
            case None:
                continue
            case file:
                if file.entity not in seen:
                    seen[file.entity] = read_current_file(file)
                match seen[file.entity]:
                    case str(whole):
                        return build_passage(chunk, file.path, whole)
                    case _:
                        continue
    return None


def find_uncut_file(connection: Connection, files: list[StoredFile]) -> CurrentFile | None:
    cut = list_cut_versions(connection)
    for file in files:
        if (file.entity, file.version) in cut:
            continue
        match read_current_file(file):
            case str(whole) if whole:
                return CurrentFile(file=file, text=whole)
            case _:
                continue
    return None


def read_held_range(connection: Connection, leased: str, now: datetime) -> Held:
    lease = read_lease(connection, leased)
    if lease.until <= now.timestamp():
        raise LeaseEnded(leased, now.timestamp() - lease.until)
    file = read_stored_file(connection, lease.chunk.file, lease.chunk.version)
    match read_current_file(file):
        case str(whole):
            return Held(lease=lease.number, passage=build_passage(lease.chunk, file.path, whole))
        case State.MISSING:
            raise FileMissing(file.path, leased)
        case State.UNREADABLE:
            raise FileUnreadable(file.path, leased)
        case _:
            raise FileChanged(file.path, leased)
