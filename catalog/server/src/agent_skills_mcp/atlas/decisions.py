from typing import Annotated

from pydantic import Discriminator, JsonValue, Tag
from sqlalchemy import Connection, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.chunks import Held
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.marks import ItemRef, read_chunk_items
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.records import Closed, EntityId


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


def save_decisions(connection: Connection, lease: int, decided: list[tuple[int, EntityId]]) -> None:
    execute_each(
        connection,
        insert(orm.Decision).prefix_with("OR REPLACE"),
        [{"lease": lease, "item": item, "entity": entity} for item, entity in decided],
    )


def list_undecided(connection: Connection, held: Held) -> list[str]:
    decided = set(connection.scalars(select(orm.Decision.item).where(orm.Decision.lease == held.lease)))
    return [each.id for each in read_chunk_items(connection, held.passage.chunk) if each.number not in decided]
