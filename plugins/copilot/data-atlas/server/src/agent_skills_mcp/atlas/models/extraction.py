from enum import StrEnum

from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel, NonEmptyText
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


class UnmatchedDirective(ClosedModel):
    directive: str
    places: int


class NamesMarked(ClosedModel):
    items: list[ItemWithCandidates]
    unmatched: list[UnmatchedDirective]


class MatchDecision(ClosedModel):
    item: ItemId = Field(description="an M id of an item")
    entity: EntityId = Field(description="the id of the entity that the item is")


class CreateDecision(ClosedModel):
    item: ItemId = Field(description="an M id of an item")
    label: NonEmptyText = Field(description="the name of the new entity")
    description: NonEmptyText = Field(description="what tells the new entity apart from others with the same name")


type Decision = MatchDecision | CreateDecision


class ItemDecided(ClosedModel):
    item: ItemId
    entity: EntityId


class ItemsResolved(ClosedModel):
    decided: list[ItemDecided]
    undecided: list[ItemId]


class StageCommitted(ClosedModel):
    range: RangeId
    stage: Stage


class ItemsUndecided(ClosedModel):
    undecided: list[ItemId]


class RangesListed(ClosedModel):
    to_mark: list[RangeId]
    to_resolve: list[RangeId]
    done: int
