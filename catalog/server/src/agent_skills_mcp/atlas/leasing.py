from datetime import datetime

from agent_skills_mcp.atlas.chunks import ChunkStore, Passage, RangeId, Stage, build_passage, split_text
from agent_skills_mcp.atlas.finding import CurrentFile, RangeFinder
from agent_skills_mcp.atlas.marking import Item, Marker
from agent_skills_mcp.atlas.marks import MarkStore
from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.atlas.settings import RangeSearchSettings


class Leased(Closed):
    range: RangeId
    stage: Stage
    path: str
    text: str
    items: list[Item]


class NothingLeft(LookupError):
    pass


class Leaser:
    def __init__(self, chunks: ChunkStore, finder: RangeFinder, marks: MarkStore, marker: Marker) -> None:
        self.chunks = chunks
        self.finder = finder
        self.marks = marks
        self.marker = marker

    def lease_range(self, settings: RangeSearchSettings, now: datetime) -> Leased:
        found = self.prepare_passage(settings.range_max, now)
        if found is None:
            raise NothingLeft
        lease = self.chunks.add_lease(found.chunk, settings.compute_lease_end(now))
        return Leased(
            range=f"R{lease}",
            stage=self.chunks.read_stage(found.chunk),
            path=str(found.path),
            text=found.text,
            items=[self.marker.build_item(each, settings) for each in self.marks.read_chunk_items(found.chunk)],
        )

    def prepare_passage(self, size: int, now: datetime) -> Passage | None:
        for stage in (Stage.RESOLVE, Stage.MARK):
            if found := self.finder.find_passage(self.chunks.list_chunks(stage, now)):
                return found
        match self.finder.find_uncut_file():
            case None:
                return None
            case file:
                return self.cut_file(file, size)

    def cut_file(self, file: CurrentFile, size: int) -> Passage:
        first, *_ = self.chunks.add_chunks(file.entity, file.version, split_text(file.text, size))
        return build_passage(first, file.path, file.text)
