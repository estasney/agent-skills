from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, GetCoreSchemaHandler, StringConstraints
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema, core_schema


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Results[Each](Closed):
    result: list[Each]


@dataclass(frozen=True)
class Lettered:
    """An id that an agent reads and sends as a letter and a number, such as Q12. The code holds the number."""

    letter: str

    def __get_pydantic_core_schema__(self, source: object, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_before_validator_function(
            lambda sent: str(sent).removeprefix(self.letter),
            core_schema.int_schema(gt=0),
            serialization=core_schema.plain_serializer_function_ser_schema(lambda number: f"{self.letter}{number}"),
        )

    def __get_pydantic_json_schema__(self, schema: CoreSchema, handler: object) -> JsonSchemaValue:
        return {"type": "string", "pattern": f"^{self.letter}[1-9][0-9]*$"}


EntityId = Annotated[int, Lettered("Q")]
ItemId = Annotated[int, Lettered("M")]
RangeId = Annotated[int, Lettered("R"), Field(description="an R id that lease_range returned")]

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Location = Annotated[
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


class Tag(Closed):
    entry: str = Field(description="an entry that list_inventory listed")
    reason: Reason = Field(description="what the entry is")


class Survey(Closed):
    untagged: list[str]
    unopened: list[str]


class Checked(Closed):
    untagged: list[str]
    unknown: list[str]


class Stage(StrEnum):
    mark = "mark"
    resolve = "resolve"
    done = "done"


class Candidate(Closed):
    id: EntityId
    label: str
    description: str


class Item(Closed):
    id: ItemId
    quotes: list[str]
    candidates: list[Candidate]


class Leased(Closed):
    range: RangeId
    stage: Stage
    path: str
    line: int
    text: str
    items: list[Item]


class NothingLeft(Closed):
    nothing_left: Literal[True] = True


class LeaseEnded(Closed):
    lease_ended: Literal[True] = True


class Unmatched(Closed):
    directive: str
    places: int


class Marked(Closed):
    items: list[Item]
    unmatched: list[Unmatched]


class Match(Closed):
    item: ItemId = Field(description="an M id of an item")
    entity: EntityId = Field(description="the id of the entity that the item is")


class Create(Closed):
    item: ItemId = Field(description="an M id of an item")
    label: Text = Field(description="the name of the new entity")
    description: Text = Field(description="what tells the new entity apart from others with the same name")


type Decision = Match | Create


class Decided(Closed):
    item: ItemId
    entity: EntityId


class Resolved(Closed):
    decided: list[Decided]
    undecided: list[ItemId]


class Committed(Closed):
    range: RangeId
    stage: Stage


class Undecided(Closed):
    undecided: list[ItemId]


class Counts(Closed):
    to_mark: int = 0
    to_resolve: int = 0
    held: int = 0
    done: int = 0


class Found(Closed):
    id: EntityId
    label: str
    description: str
    aliases: list[str]


class Hit(Closed):
    id: EntityId
    label: str
    description: str
    match: str


class Mentioned(Closed):
    entity: EntityId
    item: ItemId
    file: str
    line: int
    quote: str


class Relabel(Closed):
    label: Text = Field(description="the new label.\nThe old label becomes an alias.")


class Describe(Closed):
    description: Text = Field(description="the new description")


class Alias(Closed):
    aliases: list[Text] = Field(min_length=1, description="aliases to add.\nThe entity keeps the ones it has.")


type Change = Relabel | Describe | Alias
