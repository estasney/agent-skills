from datetime import datetime

from agent_skills_mcp.atlas.chunks import ChunkStore, RangeDone, RangeId, Stage
from agent_skills_mcp.atlas.decisions import DecisionStore
from agent_skills_mcp.atlas.finding import RangeFinder
from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.atlas.settings import RangeSettings


class Committed(Closed):
    range: RangeId
    stage: Stage


class Undecided(ValueError):
    def __init__(self, leased: str, undecided: list[str]) -> None:
        super().__init__(leased, undecided)
        self.leased = leased
        self.undecided = undecided


class Committer:
    def __init__(self, finder: RangeFinder, chunks: ChunkStore, decisions: DecisionStore) -> None:
        self.finder = finder
        self.chunks = chunks
        self.decisions = decisions

    def commit(self, settings: RangeSettings, leased: str, now: datetime) -> Committed:
        held = self.finder.read_held(leased, now)
        match self.chunks.read_stage(held.passage.chunk):
            case Stage.DONE:
                raise RangeDone(leased, (Stage.MARK, Stage.RESOLVE))
            case Stage.RESOLVE:
                if left := self.decisions.list_undecided(held):
                    raise Undecided(leased, left)
                self.chunks.commit_stage(held, Stage.RESOLVE)
            case Stage.MARK:
                self.chunks.commit_stage(held, Stage.MARK)
        self.chunks.renew_lease(held.lease, settings.compute_lease_end(now))
        return Committed(range=leased, stage=self.chunks.read_stage(held.passage.chunk))
