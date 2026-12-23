from data_atlas.chunks import ChunkStore, RangeId, Stage
from data_atlas.marking import Item, Marker
from data_atlas.marks import MarkStore
from data_atlas.records import Closed
from data_atlas.settings import RangeSearchSettings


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
            self.chunks.first_held(self.chunks.resolve_chunks(now))
            or self.chunks.reopened(now)
            or self.chunks.first_new(settings.range_max)
        )
        if found is None:
            raise NothingLeft
        lease = self.chunks.add_lease(found.chunk, now + settings.lease_seconds)
        marked = self.chunks.mark_committed(found.chunk)
        return Leased(
            range=f"R{lease}",
            stage=Stage.RESOLVE if marked else Stage.MARK,
            path=str(found.path),
            text=found.text,
            items=[self.marker.shown(each, settings) for each in self.marks.chunk_items(found.chunk)] if marked else [],
        )
