from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime

from sqlalchemy import Connection, bindparam, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.rows import execute_each
from agent_skills_mcp.atlas.entities.history import append_changes
from agent_skills_mcp.atlas.entities.names import add_names, create_entities, find_same_terms, find_targets, normalize
from agent_skills_mcp.atlas.errors import ItemsRefused, Refusal
from agent_skills_mcp.atlas.extraction.marks import read_quotes
from agent_skills_mcp.atlas.extraction.ranges import list_undecided, read_held_range, renew_lease
from agent_skills_mcp.atlas.models import changes
from agent_skills_mcp.atlas.models.extraction import Created, Decided, Decision, Match, Matched, New, Resolved, Stage
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.settings import Settings


def resolve_items(
    connection: Connection,
    agent: changes.Agent,
    settings: Settings,
    leased: int,
    decisions: Sequence[Decision],
    now: datetime,
) -> Resolved:
    held = read_held_range(connection, leased, now)
    match held.stage:
        case Stage.MARK:
            raise Refusal(
                "range",
                f"The mark stage of {Letter.RANGE.format_id(leased)} is not committed. Commit it before you resolve",
                "a range whose mark stage is committed",
            )
        case Stage.DONE:
            raise Refusal(
                "range",
                f"{Letter.RANGE.format_id(leased)} is done. Its {Stage.RESOLVE} stage is committed",
                "a range that is not done. Call lease_range for new work",
            )
        case Stage.RESOLVE:
            pass
    waiting = set(
        connection.scalars(select(orm.Item.id).where(orm.Item.chunk == held.chunk, orm.Item.committed.is_(True)))
    )
    refused = {
        each: Refusal(
            "decisions",
            f"{Letter.ITEM.format_id(each)} is not an item of {Letter.RANGE.format_id(leased)}",
            "an M id of an item of this range",
        )
        for each in map(get_item, decisions)
        if each not in waiting
    }
    decided = decide_items(connection, agent, decisions, refused, dict.fromkeys(waiting, held.lease), now)
    renew_lease(connection, settings, held, now)
    return Resolved(decided=decided, undecided=list_undecided(connection, held))


def revise_items(
    connection: Connection, agent: changes.Agent, decisions: Sequence[Decision], now: datetime
) -> list[Decided]:
    items = [get_item(each) for each in decisions]
    refused = list_unfinished(connection, items)
    leases = {
        item: lease
        for item, lease in connection.execute(
            select(orm.Item.id, orm.Item.decided_in).where(orm.Item.id.in_(build_set("items", list[int]))),
            {"items": items},
        )
        if lease is not None
    }
    return decide_items(connection, agent, decisions, refused, leases, now)


def list_unfinished(connection: Connection, items: Sequence[int]) -> dict[int, Refusal]:
    known = {
        row.id: row
        for row in connection.execute(
            select(orm.Item.id, orm.Item.committed, orm.Chunk.stage)
            .join(orm.Chunk, orm.Chunk.id == orm.Item.chunk)
            .where(orm.Item.id.in_(build_set("items", list[int]))),
            {"items": items},
        )
    }
    refused: dict[int, Refusal] = {}
    for item, name in zip(items, map(Letter.ITEM.format_id, items), strict=True):
        if item not in known:
            refused[item] = Refusal(
                "decisions", f"{name} is not an item in the database", "an M id of an item of a finished range"
            )
        elif not known[item].committed:
            refused[item] = Refusal(
                "decisions",
                f"{name} comes from a mark stage that was not committed",
                "an M id of an item of a finished range",
            )
        elif known[item].stage != Stage.DONE:
            refused[item] = Refusal(
                "decisions",
                f"The range of {name} is not finished. {name} is decided with resolve under its lease",
                "resolve for this decision",
            )
    return refused


def decide_items(
    connection: Connection,
    agent: changes.Agent,
    decisions: Sequence[Decision],
    refused: Mapping[int, Refusal],
    leases: Mapping[int, int],
    now: datetime,
) -> list[Decided]:
    chosen = {match.item: match.entity for each in decisions if isinstance(each, Matched) for match in [each.match]}
    created = {
        new.item: changes.Created(label=new.label, description=new.description)
        for each in decisions
        if isinstance(each, Created)
        for new in [each.create]
    }
    targets = find_targets(connection, chosen.values())
    refusals = list_refusals(decisions, refused, targets, find_same_terms(connection, created.values()))
    if refusals:
        raise ItemsRefused(refusals)

    made = create_entities(connection, agent, list(created.values()), now)
    entities = {
        **{item: targets[entity] for item, entity in chosen.items()},
        **{item: made[terms] for item, terms in created.items()},
    }
    store_matches(connection, agent, entities, leases, now)
    return [
        Decided(
            item=item,
            entity=entities[item],
            redirected_from=sent if (sent := chosen.get(item)) != entities[item] else None,
        )
        for item in map(get_item, decisions)
    ]


def list_refusals(
    decisions: Sequence[Decision],
    refused: Mapping[int, Refusal],
    targets: Collection[int],
    same: Mapping[changes.Created, Sequence[int]],
) -> dict[int, Refusal]:
    sent = Counter(map(get_item, decisions))
    creators: dict[tuple[str, str], int] = {}
    refusals: dict[int, Refusal] = {}
    for index, decision in enumerate(decisions):
        item = get_item(decision)
        if sent[item] > 1:
            refusals[index] = Refusal(
                "decisions",
                f"{Letter.ITEM.format_id(item)} has more than one decision in this call",
                "one decision per item in a call",
            )
            continue
        if item in refused:
            refusals[index] = refused[item]
            continue
        match decision:
            case Matched(match=Match(entity=entity)):
                if entity not in targets:
                    refusals[index] = Refusal(
                        "decisions",
                        f"{Letter.ENTITY.format_id(entity)} is not an entity in the database",
                        "the id of an entity such as a candidate",
                    )
            case Created(create=New(label=label, description=description)):
                key = normalize(label), normalize(description)
                if holders := same.get(changes.Created(label=label, description=description)):
                    held = Letter.ENTITY.format_id(holders[0])
                    refusals[index] = Refusal(
                        "decisions",
                        f"{held} already has this label and description",
                        f'a match on {held}. Send {{"match":{{"item":…,"entity":"{held}"}}}}. '
                        "Or use a create whose label or description tells the new entity apart",
                    )
                elif key in creators:
                    refusals[index] = Refusal(
                        "decisions",
                        f"decisions[{creators[key]}] in this call creates an entity with this label and description",
                        "one create for that entity in this call and match its id in a later call. "
                        "Or use a create whose label or description tells the new entity apart",
                    )
                else:
                    creators[key] = index
    return refusals


def store_matches(
    connection: Connection,
    agent: changes.Agent,
    entities: Mapping[int, int],
    leases: Mapping[int, int],
    now: datetime,
) -> None:
    before = dict(
        connection.execute(
            select(orm.Item.id, orm.Item.entity).where(orm.Item.id.in_(build_set("items", list[int]))),
            {"items": list(entities)},
        ).all()
    )
    execute_each(
        connection,
        update(orm.Item)
        .where(orm.Item.id == bindparam("decided"))
        .values(entity=bindparam("chosen"), decided_in=bindparam("holder")),
        [{"decided": item, "chosen": entity, "holder": leases[item]} for item, entity in entities.items()],
    )
    names: dict[int, set[str]] = {}
    for item, quotes in read_quotes(connection, entities).items():
        names.setdefault(entities[item], set()).update(quotes)
    add_names(connection, agent, names, now)
    append_changes(
        connection,
        agent,
        now,
        [(entity, changes.Decided(item=item, before=before[item], after=entity)) for item, entity in entities.items()],
    )


def get_item(decision: Decision) -> int:
    match decision:
        case Matched(match=Match(item=item)) | Created(create=New(item=item)):
            return item
