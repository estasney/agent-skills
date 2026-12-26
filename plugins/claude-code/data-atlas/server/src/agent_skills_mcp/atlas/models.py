from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, GetCoreSchemaHandler, StringConstraints
from pydantic_core import CoreSchema, core_schema


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Results[Each](ClosedModel):
    result: list[Each]


@dataclass(frozen=True)
class StartsWithLetter:
    """Text that is one letter and a positive whole number, such as Q12. An agent reads and sends an id in this form."""

    letter: str

    def __get_pydantic_core_schema__(self, source: object, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.str_schema(pattern=f"^{self.letter}[1-9][0-9]*$")


starts_with_q = StartsWithLetter("Q")
starts_with_m = StartsWithLetter("M")
starts_with_r = StartsWithLetter("R")

EntityId = Annotated[str, starts_with_q]
ItemId = Annotated[str, starts_with_m]
RangeId = Annotated[str, starts_with_r]
ListedRangeId = Annotated[RangeId, Field(description="an R id that list_ranges listed")]

NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
FolderLocation = Annotated[
    Path,
    AfterValidator(lambda path: path.expanduser().resolve(strict=True)),
    Field(description="the path of an existing folder"),
]


class Reason(StrEnum):
    source = "source"
    doc = "doc"
    config = "config"
    data = "data"
    generated = "generated"
    vendored = "vendored"
    test_data = "test-data"
    unknown = "unknown"


class FileTag(ClosedModel):
    entry: str = Field(description="an entry that list_inventory listed")
    reason: Reason = Field(description="what the entry is")


class InventorySurvey(ClosedModel):
    untagged: list[str]
    unopened: list[str]


class TagsChecked(ClosedModel):
    untagged: list[str]
    unknown: list[str]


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


class LinkedFile(ClosedModel):
    path: str
    reason: Reason | None


class FoundEntity(ClosedModel):
    id: EntityId
    label: str
    description: str
    aliases: list[str]
    files: list[LinkedFile]


class SearchHit(ClosedModel):
    id: EntityId
    label: str
    description: str
    match: str


class EntityMention(ClosedModel):
    entity: EntityId
    item: ItemId
    file: str
    line: int
    quote: str


class RelabelChange(ClosedModel):
    label: NonEmptyText = Field(description="the new label.\nThe old label becomes an alias.")


class DescribeChange(ClosedModel):
    description: NonEmptyText = Field(description="the new description")


class AliasChange(ClosedModel):
    aliases: list[NonEmptyText] = Field(min_length=1, description="aliases to add.\nThe entity keeps the ones it has.")


class LinkFilesChange(ClosedModel):
    files: list[NonEmptyText] = Field(
        min_length=1,
        description="absolute paths of files in the inventory to link to the entity.\n"
        "A file has one entity. A file that another entity has is refused.",
    )


class UnlinkFilesChange(ClosedModel):
    unlink_files: list[NonEmptyText] = Field(
        min_length=1, description="absolute paths of files to unlink from the entity"
    )


type Change = RelabelChange | DescribeChange | AliasChange | LinkFilesChange | UnlinkFilesChange
