from enum import StrEnum
from pathlib import Path
from typing import Annotated, ClassVar, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, GetCoreSchemaHandler, StringConstraints
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Results[Each](ClosedModel):
    result: list[Each]


class LetteredId(int):
    """An id that an agent reads and sends as a letter and a number, such as Q12. Its text form has the letter."""

    letter: ClassVar[str]

    def __str__(self) -> str:
        return f"{self.letter}{int(self)}"

    @classmethod
    def __get_pydantic_core_schema__(cls, source: object, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_before_validator_function(
            lambda sent: str(sent).removeprefix(cls.letter),
            core_schema.no_info_after_validator_function(cls, core_schema.int_schema(gt=0)),
            serialization=core_schema.plain_serializer_function_ser_schema(str),
        )

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: CoreSchema, handler: object) -> JsonSchemaValue:
        return {"type": "string", "pattern": f"^{cls.letter}[1-9][0-9]*$"}


class EntityId(LetteredId):
    letter = "Q"


class ItemId(LetteredId):
    letter = "M"


class RangeId(LetteredId):
    letter = "R"


LeasedRangeId = Annotated[RangeId, Field(description="an R id that lease_range returned")]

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


class LeasedRange(ClosedModel):
    range: RangeId
    stage: Stage
    path: str
    line: int
    text: str
    items: list[ItemWithCandidates]


class NothingLeft(ClosedModel):
    nothing_left: Literal[True] = True


class LeaseEnded(ClosedModel):
    lease_ended: Literal[True] = True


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


class RangeCounts(ClosedModel):
    to_mark: int = 0
    to_resolve: int = 0
    held: int = 0
    done: int = 0


class FoundEntity(ClosedModel):
    id: EntityId
    label: str
    description: str
    aliases: list[str]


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


type Change = RelabelChange | DescribeChange | AliasChange
