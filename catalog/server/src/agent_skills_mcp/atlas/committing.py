from agent_skills_mcp.atlas.chunks import ChunkStore, RangeDone, RangeId, Stage
from agent_skills_mcp.atlas.decisions import DecisionStore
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
    def __init__(self, chunks: ChunkStore, decisions: DecisionStore) -> None:
        self.chunks = chunks
        self.decisions = decisions

    def commit(self, settings: RangeSettings, leased: str) -> Committed:
        now = self.chunks.read_clock()
        found = self.chunks.read_lease(leased, now)
        if self.chunks.is_resolve_committed(found.passage.chunk):
            raise RangeDone(leased, (Stage.MARK, Stage.RESOLVE))
        if self.chunks.is_mark_committed(found.passage.chunk):
            if left := self.decisions.list_undecided(found):
                raise Undecided(leased, left)
            stage, after = Stage.RESOLVE, Stage.DONE
        else:
            stage, after = Stage.MARK, Stage.RESOLVE
        self.chunks.commit_stage(found, stage)
        self.chunks.renew_lease(found.lease, now, settings.lease_seconds)
        return Committed(range=leased, stage=after)
