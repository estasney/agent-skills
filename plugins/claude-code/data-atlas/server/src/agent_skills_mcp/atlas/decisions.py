import sqlite3
from typing import Annotated

from pydantic import Discriminator, JsonValue, Tag

from agent_skills_mcp.atlas.chunks import Held
from agent_skills_mcp.atlas.marks import ItemRef, MarkStore
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.records import Closed, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number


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
    item: str
    entity: EntityId
    redirected_from: EntityId | None = None


class Resolved(Closed):
    decided: list[Decided]
    undecided: list[str]


def get_item(decision: Decision) -> str:
    match decision:
        case Matched(match=Match(item=item)) | Created(create=New(item=item)):
            return item


class DecisionStore:
    def __init__(self, connection: sqlite3.Connection, marks: MarkStore) -> None:
        self.connection = connection
        self.marks = marks

    def prepare_tables(self) -> None:
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS decision (lease INTEGER NOT NULL REFERENCES lease (id), "
            "item INTEGER NOT NULL REFERENCES item (id), entity TEXT NOT NULL, PRIMARY KEY (lease, item)) STRICT",
        )

    def save_decisions(self, lease: int, decided: list[tuple[int, EntityId]]) -> None:
        self.connection.executemany(
            "INSERT OR REPLACE INTO decision VALUES (?, ?, ?)", [(lease, item, entity) for item, entity in decided]
        )

    def list_undecided(self, now: Held) -> list[str]:
        decided = {
            require_number(found)
            for (found,) in fetch_rows(self.connection, "SELECT item FROM decision WHERE lease = ?", now.lease)
        }
        return [
            f"M{each.number}" for each in self.marks.read_chunk_items(now.passage.chunk) if each.number not in decided
        ]
