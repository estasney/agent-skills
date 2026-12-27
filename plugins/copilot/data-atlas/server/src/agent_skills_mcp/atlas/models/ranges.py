from enum import StrEnum

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import RangeId
from agent_skills_mcp.atlas.models.items import ItemWithCandidates


class Stage(StrEnum):
    mark = "mark"
    resolve = "resolve"
    done = "done"


class RangeWork(ClosedModel):
    range: RangeId
    stage: Stage
    path: str
    line: int
    text: str
    items: list[ItemWithCandidates]


class StageCommitted(ClosedModel):
    range: RangeId
    stage: Stage


class RangesListed(ClosedModel):
    unmarked: list[RangeId]
    unresolved: list[RangeId]
    done: int
