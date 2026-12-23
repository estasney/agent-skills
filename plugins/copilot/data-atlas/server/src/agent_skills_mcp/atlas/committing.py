from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.chunks import RangeDone, RangeId, Stage, commit_stage, read_stage, renew_lease
from agent_skills_mcp.atlas.decisions import list_undecided
from agent_skills_mcp.atlas.finding import read_held_range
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


def commit_held_range(connection: Connection, settings: RangeSettings, leased: str, now: datetime) -> Committed:
    held = read_held_range(connection, leased, now)
    match read_stage(connection, held.passage.chunk):
        case Stage.DONE:
            raise RangeDone(leased, (Stage.MARK, Stage.RESOLVE))
        case Stage.RESOLVE:
            if left := list_undecided(connection, held):
                raise Undecided(leased, left)
            commit_stage(connection, held, Stage.RESOLVE)
        case Stage.MARK:
            commit_stage(connection, held, Stage.MARK)
    renew_lease(connection, held.lease, settings.compute_lease_end(now))
    return Committed(range=leased, stage=read_stage(connection, held.passage.chunk))
