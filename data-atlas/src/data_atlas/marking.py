from data_atlas.chunks import ChunkStore
from data_atlas.directives import positions
from data_atlas.marks import Marked, MarkStore
from data_atlas.records import Closed
from data_atlas.search import Candidate, Search
from data_atlas.settings import RangeSearchSettings, SearchSettings


class Item(Closed):
    id: str
    quotes: list[str]
    candidates: list[Candidate]


class MarkClosed(ValueError):
    def __init__(self, leased: str) -> None:
        super().__init__(leased)
        self.leased = leased


class Marker:
    def __init__(self, chunks: ChunkStore, marks: MarkStore, search: Search) -> None:
        self.chunks = chunks
        self.marks = marks
        self.search = search

    def mark(self, settings: RangeSearchSettings, leased: str, directives: list[str]) -> list[Item]:
        now = self.chunks.read_clock()
        found = self.chunks.held(leased, now)
        if self.chunks.mark_committed(found.chunk):
            raise MarkClosed(leased)
        names = {
            self.marks.stored(found, found.chunk.start + each.start, found.chunk.start + each.end): None
            for each in positions(found.text, directives)
        }
        self.chunks.renewed(found.lease, now, settings.lease_seconds)
        return [self.item(found.lease, name, settings) for name in names]

    def shown(self, marked: Marked, settings: SearchSettings) -> Item:
        return Item(
            id=f"M{marked.number}", quotes=marked.quotes, candidates=self.search.candidates(marked.name, settings)
        )

    def item(self, lease: int, name: str, settings: SearchSettings) -> Item:
        number = self.marks.one_id("SELECT id FROM item WHERE range = ? AND name = ?", lease, name)
        return Item(
            id=f"M{number}", quotes=self.marks.read_quotes(number), candidates=self.search.candidates(name, settings)
        )
