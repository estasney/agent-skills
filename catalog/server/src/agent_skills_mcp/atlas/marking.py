from datetime import datetime

from agent_skills_mcp.atlas.chunks import ChunkStore, Stage
from agent_skills_mcp.atlas.directives import find_positions
from agent_skills_mcp.atlas.finding import RangeFinder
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
    def __init__(self, finder: RangeFinder, chunks: ChunkStore, marks: MarkStore, search: Search) -> None:
        self.finder = finder
        self.chunks = chunks
        self.marks = marks
        self.search = search

    def mark(self, settings: RangeSearchSettings, leased: str, directives: list[str], now: datetime) -> list[Item]:
        found = self.finder.read_held(leased, now)
        if self.chunks.read_stage(found.passage.chunk) != Stage.MARK:
            raise MarkClosed(leased)
        numbers = {
            self.marks.store_mark(
                found, found.passage.chunk.start + each.start, found.passage.chunk.start + each.end
            ): None
            for each in find_positions(found.passage.text, directives)
        }
        self.chunks.renew_lease(found.lease, settings.compute_lease_end(now))
        return [self.build_item(self.marks.read_item(number), settings) for number in numbers]

    def build_item(self, marked: Marked, settings: SearchSettings) -> Item:
        return Item(id=marked.id, quotes=marked.quotes, candidates=self.search.find_candidates(marked.name, settings))
