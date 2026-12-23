from collections import Counter
from datetime import datetime

from agent_skills_mcp.atlas.chunks import ChunkStore, split_text
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.reading import FileReader, State
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.settings import RangeSettings


class Counts(Closed):
    not_leased: int
    held: int
    waiting_for_resolve: int
    done: int
    files_changed: int
    files_missing: int
    files_unreadable: int


class RangeCounter:
    def __init__(self, places: Places, reader: FileReader, chunks: ChunkStore) -> None:
        self.places = places
        self.reader = reader
        self.chunks = chunks

    def count_ranges(self, settings: RangeSettings, now: datetime) -> Counts:
        cut = self.chunks.list_cut_versions()
        total = Counter[str]()
        for file, version in self.places.list_file_versions():
            total += self.count_file(file, version, cut, settings.range_max, now)
        return Counts(**{name: total[name] for name in Counts.model_fields})

    def count_file(
        self, file: EntityId, version: str, cut: set[tuple[EntityId, str]], size: int, now: datetime
    ) -> Counter[str]:
        match self.reader.read_current_file(file, version):
            case (_, State.MISSING):
                return Counter(files_missing=1)
            case (_, State.UNREADABLE):
                return Counter(files_unreadable=1)
            case (_, State.CHANGED):
                return Counter(files_changed=1)
            case (_, str(whole)) if (file, version) not in cut:
                return Counter(not_leased=len(split_text(whole, size)))
            case (_, str()):
                return self.chunks.count_chunks(file, version, now)
            case _:
                return Counter()
