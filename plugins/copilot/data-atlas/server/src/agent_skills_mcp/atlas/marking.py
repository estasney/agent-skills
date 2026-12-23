from agent_skills_mcp.atlas.chunks import ChunkStore
from agent_skills_mcp.atlas.directives import find_positions
from agent_skills_mcp.atlas.marks import Marked, MarkStore
from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.atlas.search import Candidate, Search
from agent_skills_mcp.atlas.settings import RangeSearchSettings, SearchSettings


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
        found = self.chunks.read_lease(leased, now)
        if self.chunks.is_mark_committed(found.passage.chunk):
            raise MarkClosed(leased)
        names = {
            self.marks.store_mark(
                found, found.passage.chunk.start + each.start, found.passage.chunk.start + each.end
            ): None
            for each in find_positions(found.passage.text, directives)
        }
        self.chunks.renew_lease(found.lease, now, settings.lease_seconds)
        return [self.read_item(found.lease, name, settings) for name in names]

    def build_item(self, marked: Marked, settings: SearchSettings) -> Item:
        return Item(
            id=f"M{marked.number}", quotes=marked.quotes, candidates=self.search.find_candidates(marked.name, settings)
        )

    def read_item(self, lease: int, name: str, settings: SearchSettings) -> Item:
        number = self.marks.read_item_id(lease, name)
        return Item(
            id=f"M{number}",
            quotes=self.marks.read_quotes(number),
            candidates=self.search.find_candidates(name, settings),
        )
