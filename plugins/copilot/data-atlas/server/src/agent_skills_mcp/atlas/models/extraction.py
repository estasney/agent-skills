from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Discriminator, Field, JsonValue, Tag

from agent_skills_mcp.atlas.models.base import Closed, Text
from agent_skills_mcp.atlas.models.entities import Candidate
from agent_skills_mcp.atlas.models.ids import EntityId, ItemId, RangeId, RedirectedFrom, SentEntity, SentItem


class Stage(StrEnum):
    MARK = "mark"
    RESOLVE = "resolve"
    DONE = "done"


class Item(Closed):
    id: ItemId
    quotes: list[str]
    candidates: list[Candidate]


class Leased(Closed):
    range: RangeId
    stage: Stage
    path: str
    text: str
    items: list[Item]


class NothingLeft(Closed):
    nothing_left: Literal[True] = True


class Committed(Closed):
    range: RangeId
    stage: Stage


class Counts(Closed):
    not_leased: int
    held: int
    waiting_for_resolve: int
    done: int
    files_changed: int
    files_missing: int
    files_unreadable: int


class Match(Closed):
    item: SentItem = Field(description="an M id of an item")
    entity: SentEntity = Field(description="the id of the entity that the item is")


class New(Closed):
    item: SentItem = Field(description="an M id of an item")
    label: Text = Field(description="the name of the new entity")
    description: Text = Field(description="what tells the new entity apart from others with the same name")


class Matched(Closed):
    match: Match = Field(description="the choice of an entity that exists")


class Created(Closed):
    create: New = Field(description="a new entity")


def choose_decision_tag(sent: Matched | Created | JsonValue) -> str | None:
    match sent:
        case Matched():
            return "Matched"
        case Created():
            return "Created"
        case {"match": _, "create": _}:
            return None
        case {"match": _}:
            return "Matched"
        case {"create": _}:
            return "Created"
        case _:
            return None


type Decision = Annotated[
    Annotated[Matched, Tag("Matched")] | Annotated[Created, Tag("Created")],
    Discriminator(
        choose_decision_tag,
        custom_error_type="decision_key",
        custom_error_message="A decision has either the key match or the key create",
    ),
]


class Decided(Closed):
    item: ItemId
    entity: EntityId
    redirected_from: RedirectedFrom = None


class Resolved(Closed):
    decided: list[Decided]
    undecided: list[ItemId]
