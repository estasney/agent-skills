from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Discriminator, JsonValue, Tag

from agent_skills_mcp.atlas.models.base import Closed, Text
from agent_skills_mcp.atlas.models.entities import Candidate
from agent_skills_mcp.atlas.models.ids import EntityId, ItemId, RangeId, SentEntity, SentItem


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
    item: SentItem
    entity: SentEntity


class New(Closed):
    item: SentItem
    label: Text
    description: Text


class Matched(Closed):
    match: Match


class Created(Closed):
    create: New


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
    redirected_from: EntityId | None = None


class Resolved(Closed):
    decided: list[Decided]
    undecided: list[ItemId]
