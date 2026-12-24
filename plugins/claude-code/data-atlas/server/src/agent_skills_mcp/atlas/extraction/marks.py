from collections.abc import Collection, Sequence
from datetime import datetime

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.rows import execute_each, return_each
from agent_skills_mcp.atlas.entities.names import normalize
from agent_skills_mcp.atlas.entities.search import find_candidates
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.extraction.directives import Position, find_positions
from agent_skills_mcp.atlas.extraction.ranges import HeldRange, read_held_range, renew_lease
from agent_skills_mcp.atlas.models.extraction import Item, Stage
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.queries.places import join_places
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.settings import Settings


def mark_directives(
    connection: Connection, settings: Settings, leased: int, directives: Sequence[str], now: datetime
) -> list[Item]:
    held = read_held_range(connection, leased, now)
    if held.stage != Stage.MARK:
        raise Refusal(
            "range",
            f"The mark stage of {Letter.RANGE.format_id(leased)} is committed. It takes no more marks",
            "a range whose mark stage is not committed",
        )
    items = store_marks(connection, held, find_positions(held.text, directives))
    renew_lease(connection, settings, held, now)
    return build_items(connection, settings, items)


def store_marks(connection: Connection, held: HeldRange, positions: Sequence[Position]) -> list[int]:
    quotes = {each: held.text[each.start : each.stop] for each in positions}
    names = dict.fromkeys(normalize(quote) for quote in quotes.values())
    item, mention = insert(orm.Item), insert(orm.Mention)
    items = {
        name: number
        for number, name in return_each(
            connection,
            item.on_conflict_do_update(
                index_elements=[orm.Item.chunk, orm.Item.name], set_={"lease": item.excluded.lease}
            ).returning(orm.Item.id, orm.Item.name),
            [{"chunk": held.chunk, "lease": held.lease, "name": name, "committed": False} for name in names],
        )
    }
    execute_each(
        connection,
        mention.on_conflict_do_update(
            index_elements=[orm.Mention.item, orm.Mention.start, orm.Mention.stop],
            set_={"lease": mention.excluded.lease},
        ),
        [
            {
                "item": items[normalize(quote)],
                "lease": held.lease,
                "start": held.start + each.start,
                "stop": held.start + each.stop,
                "line": held.line + held.text.count("\n", 0, each.start),
                "quote": quote,
            }
            for each, quote in quotes.items()
        ],
    )
    return [items[name] for name in names]


def build_items(connection: Connection, settings: Settings, items: Collection[int]) -> list[Item]:
    names = dict(
        connection.execute(
            select(orm.Item.id, orm.Item.name).where(orm.Item.id.in_(build_set("items", list[int]))),
            {"items": list(items)},
        ).all()
    )
    quotes = read_quotes(connection, items)
    candidates = find_candidates(connection, settings, set(names.values()))
    return [Item(id=each, quotes=quotes[each], candidates=candidates[names[each]]) for each in items]


def read_quotes(connection: Connection, items: Collection[int]) -> dict[int, list[str]]:
    quotes: dict[int, list[str]] = {}
    for item, quote in connection.execute(
        select(orm.Item.id, orm.Mention.quote)
        .select_from(join_places())
        .where(orm.Item.id.in_(build_set("items", list[int])))
        .distinct()
        .order_by(orm.Item.id, orm.Mention.quote),
        {"items": list(items)},
    ):
        quotes.setdefault(item, []).append(quote)
    return quotes
