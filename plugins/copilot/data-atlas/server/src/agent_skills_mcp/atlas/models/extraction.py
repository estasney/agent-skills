from enum import StrEnum

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import EntityId, ItemId, RangeId


class Stage(StrEnum):
    mark = "mark"
    resolve = "resolve"
    done = "done"


class Candidate(ClosedModel):
    id: EntityId
    label: str
    description: str


class ItemWithCandidates(ClosedModel):
    id: ItemId
    quotes: list[str]
    candidates: list[Candidate]


class RangeWork(ClosedModel):
    range: RangeId
    stage: Stage
    path: str
    line: int
    text: str
    items: list[ItemWithCandidates]


class NamesMarked(ClosedModel):
    items: list[ItemWithCandidates]


class StageCommitted(ClosedModel):
    range: RangeId
    stage: Stage


class ItemsUndecided(ClosedModel):
    undecided: list[ItemId]


class RangesListed(ClosedModel):
    unmarked: list[RangeId]
    unresolved: list[RangeId]
    done: int
