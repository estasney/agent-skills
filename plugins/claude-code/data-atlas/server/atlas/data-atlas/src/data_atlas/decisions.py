import sqlite3
from typing import Annotated

from pydantic import Discriminator, JsonValue, Tag

from data_atlas.chunks import Held
from data_atlas.marks import ItemRef, MarkStore
from data_atlas.names import Text
from data_atlas.records import Closed, EntityId
from data_atlas.rows import number, rows


class Match(Closed):
    item: ItemRef
    entity: EntityId


class New(Closed):
    item: ItemRef
    label: Text
    description: Text


class Matched(Closed):
    match: Match


class Created(Closed):
    create: New


def decision_tag(sent: Matched | Created | JsonValue) -> str | None:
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
        decision_tag,
        custom_error_type="decision_key",
        custom_error_message="A decision has either the key match or the key create",
    ),
]


class Decided(Closed):
    item: str
    entity: EntityId
    redirected_from: EntityId | None = None


class Resolved(Closed):
    decided: list[Decided]
    undecided: list[str]


def item_of(decision: Decision) -> str:
    match decision:
        case Matched(match=Match(item=item)) | Created(create=New(item=item)):
            return item


class DecisionStore:
    def __init__(self, connection: sqlite3.Connection, marks: MarkStore) -> None:
        self.connection = connection
        self.marks = marks

    def prepare(self) -> None:
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS decision (lease INTEGER NOT NULL REFERENCES lease (id), "
            "item INTEGER NOT NULL REFERENCES item (id), entity TEXT NOT NULL, PRIMARY KEY (lease, item)) STRICT",
        )

    def save_decisions(self, lease: int, decided: list[tuple[int, EntityId]]) -> None:
        self.connection.executemany(
            "INSERT OR REPLACE INTO decision VALUES (?, ?, ?)", [(lease, item, entity) for item, entity in decided]
        )

    def undecided(self, now: Held) -> list[str]:
        decided = {
            number(found) for (found,) in rows(self.connection, "SELECT item FROM decision WHERE lease = ?", now.lease)
        }
        return [f"M{each.number}" for each in self.marks.chunk_items(now.chunk) if each.number not in decided]
