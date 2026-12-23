from datetime import datetime
from pathlib import Path

from agent_skills_mcp.atlas.chunks import (
    Chunk,
    ChunkStore,
    FileChanged,
    FileMissing,
    FileUnreadable,
    Held,
    LeaseEnded,
    Passage,
    build_passage,
)
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.reading import FileReader, State
from agent_skills_mcp.atlas.records import Closed, EntityId


class CurrentFile(Closed):
    entity: EntityId
    version: str
    path: Path
    text: str


class RangeFinder:
    def __init__(self, chunks: ChunkStore, places: Places, reader: FileReader) -> None:
        self.chunks = chunks
        self.places = places
        self.reader = reader

    def find_passage(self, chunks: list[Chunk]) -> Passage | None:
        versions = dict(self.places.list_file_versions())
        seen: dict[EntityId, tuple[Path | None, str | State]] = {}
        for chunk in chunks:
            if versions.get(chunk.file) != chunk.version:
                continue
            if chunk.file not in seen:
                seen[chunk.file] = self.reader.read_current_file(chunk.file, chunk.version)
            match seen[chunk.file]:
                case (Path() as path, str(whole)):
                    return build_passage(chunk, path, whole)
                case _:
                    continue
        return None

    def find_uncut_file(self) -> CurrentFile | None:
        cut = self.chunks.list_cut_versions()
        for file, version in self.places.list_file_versions():
            if (file, version) in cut:
                continue
            match self.reader.read_current_file(file, version):
                case (Path() as path, str(whole)) if whole:
                    return CurrentFile(entity=file, version=version, path=path, text=whole)
                case _:
                    continue
        return None

    def read_held(self, leased: str, now: datetime) -> Held:
        lease = self.chunks.read_lease(leased)
        if lease.until <= now.timestamp():
            raise LeaseEnded(leased, now.timestamp() - lease.until)
        match self.reader.read_current_file(lease.chunk.file, lease.chunk.version):
            case (Path() as path, str(whole)):
                return Held(lease=lease.number, passage=build_passage(lease.chunk, path, whole))
            case (path, State.MISSING):
                raise FileMissing(path, leased)
            case (path, State.UNREADABLE):
                raise FileUnreadable(path, leased)
            case (path, _):
                raise FileChanged(path, leased)
