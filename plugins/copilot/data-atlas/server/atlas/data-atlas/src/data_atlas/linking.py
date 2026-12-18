import json
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from urllib.request import url2pathname

from pydantic import ConfigDict, Field

from data_atlas.config import settings
from data_atlas.forms import form, words
from data_atlas.leases import Counts, Held, Lease, checked, complete, held, issue, released
from data_atlas.store import (
    Agent,
    Ask,
    EntityId,
    EntityValue,
    Mentioned,
    Start,
    Store,
    Update,
)
from data_atlas.store import (
    Create as Made,
)
from data_atlas.work import Closed, NothingOpen, chain, chosen, clock, distinct, model, parents, prepared, under


class Candidate(Closed):
    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)

    id: EntityId
    label: str | None
    aliases: list[str]
    class_: str | None = Field(serialization_alias="class")


class NameItem(Closed):
    id: str
    quotes: list[str]
    mentions: int
    contexts: list[str]
    candidates: list[Candidate]


class Link(Closed):
    decision: Literal["link"]
    name_items: Annotated[list[str], Field(min_length=1)]
    entity: EntityId


class Create(Closed):
    decision: Literal["create"]
    name_items: Annotated[list[str], Field(min_length=1)]
    label: Annotated[str, Field(min_length=1)]


Decision = Annotated[Link | Create, Field(discriminator="decision")]


class Result(Closed):
    applied: bool
    entity: EntityId | None = None
    reason: str | None = None


class Refusal(ValueError):
    def __init__(self, reason: str, entity: str | None = None) -> None:
        super().__init__(reason)
        self.entity = entity


class Span(Closed):
    id: int
    file: str
    version: str
    start: int
    stop: int
    quote: str
    item: int | None
    record: str | None
    entity: str | None
    status: str


def spans(store: Store, where: str, *args: str | float) -> list[Span]:
    return [
        Span(
            id=found,
            file=file,
            version=version,
            start=start,
            stop=stop,
            quote=quote,
            item=item,
            record=record,
            entity=entity,
            status=status,
        )
        for found, file, version, start, stop, quote, item, record, entity, status in store.connection.execute(
            "SELECT s.id, s.file, s.version, s.start, s.stop, s.quote, s.item, s.record, s.entity, s.status "
            f"FROM span s LEFT JOIN item i ON i.id = s.item WHERE {where} ORDER BY s.id",
            args,
        )
    ]


def item_name(item: int) -> str:
    return f"N{item}"


def item_number(name: str) -> int:
    match name[:1], name[1:]:
        case "N", digits if digits.isdigit():
            return int(digits)
        case _:
            raise Refusal(f"no name item {name!r}")


def phrase(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def searched(store: Store, table: str, tokens: list[str]) -> list[str]:
    if not tokens:
        return []
    return [
        entity
        for (entity,) in store.connection.execute(
            f"SELECT n.entity FROM {table} JOIN name n ON n.id = {table}.rowid WHERE {table} MATCH ? "
            f"ORDER BY bm25({table}), n.id",
            (" OR ".join(phrase(token) for token in tokens),),
        )
    ]


def living(store: Store, entity: str) -> bool:
    return entity.startswith("Q") and store.redirect_of(entity) is None and not store.removed(entity)


def ranked(store: Store, quote: str) -> list[str]:
    equal = [entity for (entity,) in store.connection.execute("SELECT entity FROM name WHERE form = ?", (form(quote),))]
    tokens = words(quote).split()
    by_words = searched(store, "name_words", tokens)
    by_trigrams = searched(store, "name_trigrams", [token for token in tokens if len(token) >= 3])
    return [entity for entity in dict.fromkeys([*equal, *by_words, *by_trigrams]) if living(store, entity)]


def class_of(store: Store, entity: str) -> str | None:
    for each in store.statements(entity):
        match each.value:
            case EntityValue(id=found) if each.property == Start.INSTANCE_OF:
                return found
            case _:
                pass
    return None


def string_of(store: Store, entity: str, prop: Start) -> str | None:
    found = store.connection.execute(
        "SELECT value FROM current WHERE subject = ? AND property = ? AND value_type = 'string' "
        "ORDER BY CAST(substr(statement, 2) AS INTEGER) LIMIT 1",
        (entity, prop.value),
    ).fetchone()
    return None if found is None else found[0]


def described(store: Store, entity: str) -> Candidate:
    kind = class_of(store, entity)
    return Candidate(
        id=entity,
        label=store.label(entity),
        aliases=store.aliases(entity),
        class_=None if kind is None else store.label(kind) or kind,
    )


def candidate_ids(store: Store, quotes: list[str]) -> list[str]:
    return list(dict.fromkeys(entity for quote in quotes for entity in ranked(store, quote)))[
        : settings().max_candidates
    ]


def context(store: Store, span: Span) -> str:
    width = settings().context_chars
    found = store.connection.execute(
        "SELECT substr(body, ?, ?) FROM text WHERE version = ?",
        (max(0, span.start - width) + 1, span.stop + width - max(0, span.start - width), span.version),
    ).fetchone()
    return "" if found is None else found[0]


def created_number(store: Store, entity: str) -> int:
    found = store.connection.execute("SELECT min(number) FROM change WHERE entity = ?", (entity,)).fetchone()
    return found[0] or 0


def last_number(store: Store) -> int:
    found = store.connection.execute("SELECT max(number) FROM change").fetchone()
    return found[0] or 0


def item_spans(store: Store, item: int) -> list[Span]:
    return spans(store, "s.item = ? AND s.status IN ('open', 'linked')", item)


def stale(store: Store, item: int) -> bool:
    match store.connection.execute(
        "SELECT d.entity, d.candidates, d.number, i.form FROM decision d JOIN item i ON i.id = d.item WHERE d.item = ?",
        (item,),
    ).fetchall():
        case [(entity, recorded, number, _)]:
            seen = json.loads(recorded)
            quotes = list(dict.fromkeys(each.quote for each in item_spans(store, item)))
            fresh = [
                each
                for each in candidate_ids(store, quotes)
                if each not in seen and each != entity and created_number(store, each) > number
            ]
            merged = [each for each in [*seen, entity] if store.redirect_of(each) is not None]
            return bool(fresh or merged)
        case _:
            return False


def stale_items(store: Store) -> list[tuple[int, str]]:
    return [
        (item, scope)
        for item, scope in store.connection.execute(
            "SELECT d.item, i.scope FROM decision d JOIN item i ON i.id = d.item "
            "WHERE EXISTS (SELECT 1 FROM span s WHERE s.item = d.item AND s.status = 'linked') ORDER BY d.item"
        )
        if stale(store, item)
    ]


def step() -> str:
    return "link"


def item_held(store: Store, item: int, now: float) -> Held:
    return held(store, step(), item_name(item), now)


def free_spans(store: Store, now: float) -> list[Span]:
    return [
        each
        for each in spans(store, "s.status = 'open'")
        if each.item is None or item_held(store, each.item, now) == "free"
    ]


def remaining_names(store: Store, scope: str | None, now: float) -> Counts:
    prepared(store)
    up = parents(store)
    states: dict[str, Held] = {}
    for each in spans(store, "s.status = 'open'"):
        if under(each.file, scope, up):
            match each.item:
                case None:
                    states.setdefault(f"form {form(each.quote)}", "free")
                case item:
                    states[item_name(item)] = item_held(store, item, now)
    for item, item_scope in stale_items(store):
        if under(item_scope, scope, up):
            states[item_name(item)] = item_held(store, item, now)
    found = list(states.values())
    return Counts(open=found.count("free"), leased=found.count("leased"), failed=found.count("failed"))


def offered_for(store: Store, item: int, quotes: list[str]) -> list[str]:
    found = candidate_ids(store, quotes)
    store.connection.execute("UPDATE item SET offered = ? WHERE id = ?", (json.dumps(found), item))
    return found


def shown(store: Store, item: int) -> NameItem:
    found = item_spans(store, item)
    quotes = [quote for quote, _ in Counter(each.quote for each in found).most_common()]
    return NameItem(
        id=item_name(item),
        quotes=quotes,
        mentions=len(found),
        contexts=[context(store, each) for each in found[: settings().contexts_per_item]],
        candidates=[described(store, entity) for entity in offered_for(store, item, quotes)],
    )


def lease_names(store: Store, scope: str | None) -> Lease[list[NameItem]]:
    batch = settings().batch_size
    now = clock()
    with store.transaction():
        prepared(store)
        up = parents(store)
        free = free_spans(store, now)
        stale_free = [
            (item, item_scope) for item, item_scope in stale_items(store) if item_held(store, item, now) == "free"
        ]
        units = [
            *((each.file, form(each.quote)) for each in free),
            *((item_scope, f"stale {item}") for item, item_scope in stale_free),
        ]
        scope = chosen(store, scope, distinct(units, up), "link")
        groups: dict[str, list[Span]] = {}
        for each in free:
            if under(each.file, scope, up):
                groups.setdefault(form(each.quote), []).append(each)
        items: list[int] = []
        for key, members in groups.items():
            if len(items) >= batch:
                break
            item = store.connection.execute(
                "INSERT INTO item (scope, form, offered) VALUES (?, ?, '[]') "
                "ON CONFLICT (scope, form) DO UPDATE SET scope = excluded.scope RETURNING id",
                (scope, key),
            ).fetchone()[0]
            if item_held(store, item, now) != "free":
                continue
            store.connection.executemany("UPDATE span SET item = ? WHERE id = ?", [(item, each.id) for each in members])
            items.append(item)
        items.extend(item for item, item_scope in stale_free if under(item_scope, scope, up) and item not in items)
        items = items[:batch]
        if not items:
            raise NothingOpen(f"no name item under {scope} is open")
        return Lease[list[NameItem]](
            id=issue(store, step(), [item_name(item) for item in items], now),
            items=[shown(store, item) for item in items],
        )


def file_uri(store: Store, file: str) -> str:
    path = string_of(store, file, Start.PATH) or "."
    for at in chain(file, parents(store)):
        location = string_of(store, at, Start.LOCATION)
        if location is not None:
            return (Path(url2pathname(urlsplit(location).path)) / path).as_uri()
    return file


def names_of(store: Store, entity: str) -> set[str]:
    return {form(each) for each in [store.label(entity) or "", *store.aliases(entity)] if each}


def clash(store: Store, values: list[str]) -> str | None:
    wanted = {form(each) for each in values}
    for entity, found in store.connection.execute("SELECT entity, form FROM name ORDER BY id"):
        if found in wanted and living(store, entity):
            return entity
    return None


def items_of(store: Store, names: list[str]) -> list[int]:
    numbers = list(dict.fromkeys(item_number(each) for each in names))
    for each in numbers:
        if store.connection.execute("SELECT 1 FROM item WHERE id = ?", (each,)).fetchone() is None:
            raise Refusal(f"no name item {item_name(each)}")
    return numbers


def decided(store: Store, item: int) -> str | None:
    found = store.connection.execute("SELECT entity FROM decision WHERE item = ?", (item,)).fetchone()
    return None if found is None else found[0]


def settled(store: Store, items: list[int]) -> str | None:
    entities = {decided(store, each) for each in items}
    match list(entities):
        case [str() as entity] if not any(stale(store, each) for each in items) and not any(
            spans(store, "s.item = ? AND s.status = 'open'", each) for each in items
        ):
            return entity
        case _:
            return None


def movable(store: Store, items: list[int]) -> list[Span]:
    found = [each for item in items for each in item_spans(store, item)]
    if not found:
        raise Refusal("the name items have no mention to link")
    for item in items:
        entity = decided(store, item)
        if (
            entity is not None
            and not stale(store, item)
            and spans(store, "s.item = ? AND s.status = 'open'", item) == []
        ):
            raise Refusal(f"{item_name(item)} is decided: it links to {entity}", entity)
    return found


def attach(store: Store, agent: Agent, entity: str, found: list[Span], items: list[int]) -> None:
    for each in found:
        if each.record is not None and each.entity is not None and each.entity != entity and living(store, each.entity):
            store.apply(agent, [Update(entity=each.entity, remove_mentions=[each.record])])
    names = names_of(store, entity)
    aliases = [quote for quote in dict.fromkeys(each.quote for each in found) if form(quote) not in names]
    fresh = [each for each in found if not (each.entity == entity and each.record is not None)]
    records = [
        Mentioned(
            file=each.file,
            version=each.version,
            start=each.start,
            end=each.stop,
            quote=each.quote,
            reference=store.reference(agent, file_uri(store, each.file)),
        )
        for each in fresh
    ]
    store.apply(agent, [Update(entity=entity, add_aliases=aliases, add_mentions=records)])
    for each in fresh:
        record = store.connection.execute(
            "SELECT id FROM mention WHERE entity = ? AND file = ? AND version = ? AND start = ? AND stop = ? "
            "AND to_seq IS NULL ORDER BY CAST(substr(id, 2) AS INTEGER) DESC LIMIT 1",
            (entity, each.file, each.version, each.start, each.stop),
        ).fetchone()[0]
        store.connection.execute(
            "UPDATE span SET status = 'linked', entity = ?, record = ? WHERE id = ?", (entity, record, each.id)
        )
    number = last_number(store)
    for item in items:
        offered = store.connection.execute("SELECT offered FROM item WHERE id = ?", (item,)).fetchone()[0]
        store.connection.execute("INSERT OR REPLACE INTO decision VALUES (?, ?, ?, ?)", (item, entity, offered, number))


def linked(store: Store, agent: Agent, items: list[int], entity: str) -> str:
    if not living(store, entity):
        target = store.redirect_of(entity)
        raise Refusal(
            f"{entity} is not a live entity" + ("" if target is None else f"; it redirects to {target}"), target
        )
    attach(store, agent, entity, movable(store, items), items)
    return entity


def created(store: Store, agent: Agent, items: list[int], label: str) -> str:
    found = movable(store, items)
    quotes = list(dict.fromkeys(each.quote for each in found))
    existing = clash(store, [label, *quotes])
    if existing is not None:
        raise Refusal(f"{existing} has a name with the same token form", existing)
    aliases = [quote for quote in quotes if form(quote) != form(label)]
    [entity] = store.apply(agent, [Made(label=label, aliases=list(dict.fromkeys(aliases)))])
    attach(store, agent, entity, found, items)
    return entity


def applied(store: Store, agent: Agent, decision: Link | Create) -> Result:
    items = items_of(store, decision.name_items)
    done = settled(store, items)
    match decision:
        case Link(entity=entity) if done == entity:
            return Result(applied=True, entity=entity)
        case Create(label=label) if done is not None and store.label(done) == label:
            return Result(applied=True, entity=done)
        case Link(entity=entity):
            return Result(applied=True, entity=linked(store, agent, items, entity))
        case Create(label=label):
            return Result(applied=True, entity=created(store, agent, items, label))


@contextmanager
def alone(store: Store) -> Generator[None]:
    store.connection.execute("SAVEPOINT alone")
    try:
        yield
    except BaseException:
        store.connection.execute("ROLLBACK TO alone")
        store.connection.execute("RELEASE alone")
        raise
    store.connection.execute("RELEASE alone")


def leased_items(keys: list[str], decision: Link | Create) -> None:
    outside = [each for each in decision.name_items if each not in keys]
    if outside:
        raise Refusal(f"{', '.join(outside)} are not in this lease")


def link(store: Store, lease: str, decisions: list[Link | Create]) -> list[Result]:
    results: list[Result] = []
    with store.transaction():
        prepared(store)
        keys = checked(store, step(), lease, clock())
        for decision in decisions:
            try:
                with alone(store):
                    leased_items(keys, decision)
                    results.append(applied(store, model(), decision))
                    for each in decision.name_items:
                        complete(store, lease, each)
            except Refusal as why:
                results.append(Result(applied=False, entity=why.entity, reason=str(why)))
    return results


def ask_user(store: Store, name_item: str) -> str:
    with store.transaction():
        prepared(store)
        [item] = items_of(store, [name_item])
        about = item_name(item)
        asked = store.questions(about)
        if asked:
            return asked[0].id
        found = spans(store, "s.item = ? AND s.status = 'open'", item)
        if not found:
            raise Refusal(f"{about} has no open mention")
        quotes = list(dict.fromkeys(each.quote for each in found))
        [question] = store.apply(model(), [Ask(about=about, options=[*candidate_ids(store, quotes), "new", "none"])])
        store.connection.execute("UPDATE span SET status = 'waiting' WHERE item = ? AND status = 'open'", (item,))
        released(store, step(), about)
        return question


def answered_item(store: Store, agent: Agent, about: str, option: str) -> None:
    item = item_number(about)
    store.connection.execute("UPDATE span SET status = 'open' WHERE item = ? AND status = 'waiting'", (item,))
    match option:
        case "none":
            store.connection.execute("UPDATE span SET status = 'dropped' WHERE item = ? AND status = 'open'", (item,))
        case "new":
            quotes = [each.quote for each in spans(store, "s.item = ? AND s.status = 'open'", item)]
            label = Counter(quotes).most_common(1)[0][0]
            existing = clash(store, [label])
            match existing:
                case None:
                    created(store, agent, [item], label)
                case str():
                    linked(store, agent, [item], existing)
        case entity:
            linked(store, agent, [item], store.resolved(entity))
