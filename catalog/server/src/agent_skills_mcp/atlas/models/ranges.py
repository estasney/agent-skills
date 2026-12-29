from enum import StrEnum

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import RangeId


class Stage(StrEnum):
    mark = "mark"
    resolve = "resolve"
    done = "done"


class TextRange(ClosedModel):
    range: RangeId
    stage: Stage
    path: str
    line: int
    text: str


class RangesListed(ClosedModel):
    unmarked: list[RangeId]
    unresolved: list[RangeId]
    done: int
