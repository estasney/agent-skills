from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.chunks import Stage, read_stage, renew_lease
from agent_skills_mcp.atlas.directives import find_positions
from agent_skills_mcp.atlas.finding import read_held_range
from agent_skills_mcp.atlas.marks import Marked, read_item, store_mark
from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.atlas.search import Candidate, find_candidates
from agent_skills_mcp.atlas.settings import RangeSearchSettings, SearchSettings


class Item(Closed):
    id: str
    quotes: list[str]
    candidates: list[Candidate]


class MarkClosed(ValueError):
    def __init__(self, leased: str) -> None:
        super().__init__(leased)
        self.leased = leased


def mark_directives(
    connection: Connection, settings: RangeSearchSettings, leased: str, directives: list[str], now: datetime
) -> list[Item]:
    found = read_held_range(connection, leased, now)
    if read_stage(connection, found.passage.chunk) != Stage.MARK:
        raise MarkClosed(leased)
    numbers = {
        store_mark(
            connection, found, found.passage.chunk.start + each.start, found.passage.chunk.start + each.end
        ): None
        for each in find_positions(found.passage.text, directives)
    }
    renew_lease(connection, found.lease, settings.compute_lease_end(now))
    return build_items(connection, [read_item(connection, number) for number in numbers], settings)


def build_items(connection: Connection, marked: list[Marked], settings: SearchSettings) -> list[Item]:
    candidates = find_candidates(connection, {each.name for each in marked}, settings)
    return [Item(id=each.id, quotes=each.quotes, candidates=candidates[each.name]) for each in marked]
