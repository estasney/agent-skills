from agent_skills_mcp.atlas.chunks import ChunkStore, RangeId, Stage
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
    def __init__(self, chunks: ChunkStore, marks: MarkStore, marker: Marker) -> None:
        self.chunks = chunks
        self.marks = marks
        self.marker = marker

    def lease_range(self, settings: RangeSearchSettings) -> Leased:
        now = self.chunks.read_clock()
        found = (
            self.chunks.find_first_current(self.chunks.list_chunks_to_resolve(now))
            or self.chunks.find_chunk_to_mark(now)
            or self.chunks.cut_next_file(settings.range_max)
        )
        if found is None:
            raise NothingLeft
        lease = self.chunks.add_lease(found.chunk, now + settings.lease_seconds)
        marked = self.chunks.is_mark_committed(found.chunk)
        return Leased(
            range=f"R{lease}",
            stage=Stage.RESOLVE if marked else Stage.MARK,
            path=str(found.path),
            text=found.text,
            items=[self.marker.build_item(each, settings) for each in self.marks.read_chunk_items(found.chunk)]
            if marked
            else [],
        )
