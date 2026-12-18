import json
from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from data_atlas.config import settings
from data_atlas.forms import form
from data_atlas.leases import Counts, Lease, checked, complete, held, issue
from data_atlas.linking import Refusal, Result, Span, alone, context, file_uri, living, spans
from data_atlas.store import Agent, Ask, Claim, Create, EntityId, EntityValue, Redirect, Start, Store, Update
from data_atlas.work import (
    Closed,
    NothingOpen,
    Page,
    chosen,
    clock,
    decoded_cursor,
    distinct,
    encoded_cursor,
    model,
    parents,
    prepared,
    under,
)


class ClassInfo(Closed):
    id: EntityId
    label: str | None
    status: Literal["approved", "proposed"]


class Unclassified(Closed):
    id: EntityId
    label: str | None
    aliases: list[str]
    contexts: list[str]


class Assign(Closed):
    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True, validate_by_name=True)

    entity: EntityId
    class_: Annotated[EntityId, Field(validation_alias="class", serialization_alias="class")]


def by_number(ids: set[str]) -> list[str]:
    return sorted(ids, key=lambda each: int(each[1:]))


def classes(store: Store) -> list[str]:
    values = {
        value
        for (value,) in store.connection.execute(
            "SELECT DISTINCT value FROM current WHERE property = ? AND value_type = 'entity'",
            (Start.INSTANCE_OF.value,),
        )
    }
    proposed = {about for (about,) in store.connection.execute("SELECT about FROM question WHERE about LIKE 'Q%'")}
    return by_number({each for each in values | proposed if living(store, each)})


def proposed(store: Store) -> set[str]:
    return {
        about
        for (about,) in store.connection.execute("SELECT about FROM question WHERE about LIKE 'Q%' AND answer IS NULL")
    }


def list_classes(store: Store, cursor: str | None) -> Page[ClassInfo]:
    after = decoded_cursor(cursor)
    size = settings().page_size
    open_ones = proposed(store)
    found = [each for each in classes(store) if after is None or int(each[1:]) > int(after[1:])]
    page = found[:size]
    return Page[ClassInfo](
        items=[
            ClassInfo(id=each, label=store.label(each), status="proposed" if each in open_ones else "approved")
            for each in page
        ],
        next_cursor=encoded_cursor(page[-1]) if len(found) > size else None,
    )


def mention_files(store: Store, entity: str) -> list[str]:
    return [
        file
        for (file,) in store.connection.execute(
            "SELECT DISTINCT file FROM mention WHERE entity = ? AND to_seq IS NULL", (entity,)
        )
    ]


def has_class(store: Store, entity: str) -> bool:
    return (
        store.connection.execute(
            "SELECT 1 FROM current WHERE subject = ? AND property = ?", (entity, Start.INSTANCE_OF.value)
        ).fetchone()
        is not None
    )


def stale_assign(store: Store, entity: str) -> bool:
    match store.connection.execute("SELECT class FROM assigned WHERE entity = ?", (entity,)).fetchall():
        case [(kind,)]:
            return store.redirect_of(kind) is not None
        case _:
            return False


def unclassified(store: Store) -> list[str]:
    known = classes(store)
    kinds = set(known)
    mentioned = {
        entity for (entity,) in store.connection.execute("SELECT DISTINCT entity FROM mention WHERE to_seq IS NULL")
    }
    return by_number(
        {
            entity
            for entity in mentioned
            if entity not in kinds
            and living(store, entity)
            and (not has_class(store, entity) or stale_assign(store, entity))
        }
    )


def step() -> str:
    return "classify"


def under_scope(store: Store, entity: str, scope: str | None, up: dict[str, str]) -> bool:
    return any(under(file, scope, up) for file in mention_files(store, entity))


def remaining_entities(store: Store, scope: str | None, now: float) -> Counts:
    prepared(store)
    up = parents(store)
    found = [
        held(store, step(), entity, now) for entity in unclassified(store) if under_scope(store, entity, scope, up)
    ]
    return Counts(open=found.count("free"), leased=found.count("leased"), failed=found.count("failed"))


def mention_spans(store: Store, entity: str) -> list[Span]:
    return spans(store, "s.entity = ? AND s.status = 'linked'", entity)


def lease_entities(store: Store, scope: str | None) -> Lease[list[Unclassified]]:
    chosen_settings = settings()
    now = clock()
    with store.transaction():
        prepared(store)
        up = parents(store)
        free = [entity for entity in unclassified(store) if held(store, step(), entity, now) == "free"]
        units = [(file, entity) for entity in free for file in mention_files(store, entity)]
        scope = chosen(store, scope, distinct(units, up), "classify")
        picked = [entity for entity in free if under_scope(store, entity, scope, up)][: chosen_settings.batch_size]
        if not picked:
            raise NothingOpen(f"no entity under {scope} is open")
        return Lease[list[Unclassified]](
            id=issue(store, step(), picked, now),
            items=[
                Unclassified(
                    id=entity,
                    label=store.label(entity),
                    aliases=store.aliases(entity),
                    contexts=[
                        context(store, each)
                        for each in mention_spans(store, entity)[: chosen_settings.contexts_per_item]
                    ],
                )
                for entity in picked
            ],
        )


def reference_for(store: Store, agent: Agent, entity: str) -> str:
    files = mention_files(store, entity)
    return store.reference(agent, file_uri(store, files[0]) if files else entity)


def assigned(store: Store, agent: Agent, decision: Assign, keys: list[str]) -> Result:
    entity = decision.entity
    if entity not in keys:
        raise Refusal(f"{entity} is not in this lease")
    kind = decision.class_
    if not living(store, entity):
        raise Refusal(f"{entity} is not a live entity")
    known = classes(store)
    if entity in known:
        raise Refusal(f"{entity} is a class")
    if kind not in known:
        target = store.redirect_of(kind)
        raise Refusal(f"{kind} is not a class" + ("" if target is None else f"; it redirects to {target}"), target)
    current = [each for each in store.statements(entity) if each.property == Start.INSTANCE_OF]
    if [each.value for each in current] == [EntityValue(id=kind)] and not stale_assign(store, entity):
        return Result(applied=True, entity=entity)
    store.apply(
        agent,
        [
            Update(
                entity=entity,
                remove=[each.id for each in current if each.value != EntityValue(id=kind)],
                add=[
                    Claim(
                        property=Start.INSTANCE_OF.value,
                        value=EntityValue(id=kind),
                        references=frozenset({reference_for(store, agent, entity)}),
                    )
                ],
            )
        ],
    )
    [statement] = [each.id for each in store.statements(entity) if each.property == Start.INSTANCE_OF]
    store.connection.execute(
        "INSERT OR REPLACE INTO assigned VALUES (?, ?, ?, ?)", (entity, kind, json.dumps(known), statement)
    )
    return Result(applied=True, entity=entity)


def classify(store: Store, lease: str, decisions: list[Assign]) -> list[Result]:
    results: list[Result] = []
    with store.transaction():
        prepared(store)
        keys = checked(store, step(), lease, clock())
        for decision in decisions:
            try:
                with alone(store):
                    results.append(assigned(store, model(), decision, keys))
                    complete(store, lease, decision.entity)
            except Refusal as why:
                results.append(Result(applied=False, entity=why.entity, reason=str(why)))
    return results


def same_form(store: Store, label: str) -> str | None:
    wanted = form(label)
    for each in classes(store):
        if wanted in {form(name) for name in [store.label(each) or "", *store.aliases(each)] if name}:
            return each
    return None


def propose_class(store: Store, label: str) -> str:
    with store.transaction():
        prepared(store)
        existing = same_form(store, label)
        if existing is not None:
            raise Refusal(f"class {existing} has the same token form", existing)
        others = classes(store)
        [made] = store.apply(model(), [Create(label=label)])
        store.apply(model(), [Ask(about=made, options=["approve", *others])])
        return made


def merged(store: Store, agent: Agent, source: str, target: str) -> None:
    for (entity,) in store.connection.execute(
        "SELECT DISTINCT subject FROM current WHERE property = ? AND value_type = 'entity' AND value = ?",
        (Start.INSTANCE_OF.value, source),
    ).fetchall():
        moved = [
            each
            for each in store.statements(entity)
            if each.property == Start.INSTANCE_OF and each.value == EntityValue(id=source)
        ]
        store.apply(
            agent,
            [
                Update(
                    entity=entity,
                    remove=[each.id for each in moved],
                    add=[
                        Claim(
                            property=Start.INSTANCE_OF.value, value=EntityValue(id=target), references=each.references
                        )
                        for each in moved
                    ],
                )
            ],
        )
    store.apply(agent, [Redirect(entity=source, target=target)])


def answered_class(store: Store, agent: Agent, about: str, option: str) -> None:
    match option:
        case "approve":
            return
        case target:
            merged(store, agent, about, store.resolved(target))
