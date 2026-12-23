from pathlib import Path

from data_atlas.ranges import ItemRef, current, line_at, prepared
from data_atlas.settings import DatabaseSettings, StoredSearchSettings
from data_atlas.store import (
    BuiltIn,
    Candidate,
    Closed,
    EntityId,
    Hit,
    Inventoried,
    ItemId,
    Merge,
    PathNamed,
    RemovedEntity,
    Store,
    Terms,
    Text,
    UnknownEntity,
    built_in,
    existing,
    number,
    rows,
    text,
    worker_agent,
)


class Found(Closed):
    id: EntityId
    redirected_from: EntityId | None = None
    label: str | None
    description: str | None
    aliases: list[str]


class NoLine(LookupError):
    def __init__(self, missing: list[tuple[EntityId, str, str]]) -> None:
        super().__init__(
            "; ".join(
                f"{entity} is mentioned as {quote!r} in {file}, which changed or is gone since it was marked "
                "before lines were stored, so its line is not known"
                for entity, file, quote in missing
            )
        )
        self.missing = missing


type Barred = UnknownEntity | BuiltIn | RemovedEntity | Inventoried


class MergeRefused(ValueError):
    def __init__(self, failures: dict[int, Barred]) -> None:
        self.failures = failures
        super().__init__("; ".join(f"entities[{index}]: {why}" for index, why in failures.items()))


class SameEntity(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(f"the two ids are one entity, {entity}")


class NothingToEdit(ValueError):
    pass


class Mentioned(Closed):
    entity: EntityId
    redirected_from: EntityId | None = None
    item: ItemRef
    file: str
    line: int
    quote: str


def found(store: Store, entity: EntityId) -> Found:
    store.known(entity)
    target = store.target(entity)
    return Found(
        id=target,
        redirected_from=None if target == entity else entity,
        label=store.label(target),
        description=store.description(target),
        aliases=store.aliases(target),
    )


def lookup(settings: DatabaseSettings, entities: list[EntityId]) -> list[Found]:
    store = existing(settings)
    try:
        return [found(store, entity) for entity in entities]
    finally:
        store.close()


def candidates(settings: StoredSearchSettings, name: str) -> list[Candidate]:
    store = existing(settings)
    try:
        return store.candidates(name, settings)
    finally:
        store.close()


def search(settings: StoredSearchSettings, name: str) -> list[Hit]:
    store = existing(settings)
    try:
        return store.search(name, settings)
    finally:
        store.close()


def where(store: Store, entity: EntityId) -> tuple[list[Mentioned], list[tuple[EntityId, str, str]]]:
    store.known(entity)
    target = store.target(entity)
    places: dict[str, str] = {}
    found: list[Mentioned] = []
    missing: list[tuple[EntityId, str, str]] = []
    for annotation, item, file, version, start, stored, quote in rows(
        store.connection,
        "SELECT a.id, (SELECT i.id FROM mention n JOIN item i ON i.id = n.item JOIN lease l ON l.id = i.range "
        "JOIN stage_commit s ON s.chunk = l.chunk AND s.stage = 'mark' AND s.lease = l.id WHERE n.annotation = a.id), "
        "a.file, a.version, a.start, a.line, a.exact FROM entity_mention m "
        "JOIN annotation a ON a.id = m.annotation "
        "WHERE m.entity = ? ORDER BY CAST(substr(a.file, 2) AS INTEGER), a.start, a.stop, a.id",
        target,
    ):
        held = text(file)
        if held not in places:
            places[held] = str(store.place(held) or store.label(held) or held)
        line = stored if stored is not None else restored(store, number(annotation), held, text(version), number(start))
        if line is None:
            missing.append((entity, places[held], text(quote)))
            continue
        found.append(
            Mentioned(
                entity=target,
                redirected_from=None if target == entity else entity,
                item=f"M{number(item)}",
                file=places[held],
                line=number(line),
                quote=text(quote),
            )
        )
    return found, missing


def restored(store: Store, annotation: int, file: EntityId, version: str, start: int) -> int | None:
    match current(store, file, version):
        case (Path(), str(whole)):
            line = line_at(whole, start)
            store.connection.execute("UPDATE annotation SET line = ? WHERE id = ?", (line, annotation))
            return line
        case _:
            return None


def mentions(settings: DatabaseSettings, entities: list[EntityId]) -> list[Mentioned]:
    store = existing(settings)
    try:
        with store.transaction():
            prepared(store)
            found = [where(store, entity) for entity in dict.fromkeys(entities)]
    finally:
        store.close()
    if missing := [each for _, lost in found for each in lost]:
        raise NoLine(missing)
    return [each for rows_of, _ in found for each in rows_of]


def changeable(store: Store, entity: ItemId) -> EntityId:
    store.known(entity)
    target = store.target(entity)
    if built_in(target):
        raise BuiltIn(target)
    if store.removed(target):
        raise RemovedEntity(target)
    return target


def mergeable(store: Store, entity: ItemId) -> EntityId:
    target = changeable(store, entity)
    if store.inventoried(target):
        raise Inventoried(target)
    return target


def merge(settings: DatabaseSettings, entities: list[ItemId]) -> Found:
    store = existing(settings)
    try:
        with store.transaction():
            targets: list[EntityId] = []
            failures: dict[int, Barred] = {}
            for index, entity in enumerate(entities):
                try:
                    targets.append(mergeable(store, entity))
                except (UnknownEntity, BuiltIn, RemovedEntity, Inventoried) as why:
                    failures[index] = why
            if failures:
                raise MergeRefused(failures)
            if len(set(targets)) == 1:
                raise SameEntity(targets[0])
            [kept] = store.apply(worker_agent(), [Merge(entities=frozenset(targets))])
            return found(store, kept)
    finally:
        store.close()


def revised(
    store: Store, entity: EntityId, label: Text | None, description: Text | None, aliases: list[Text] | None
) -> Terms:
    before = store.label(entity)
    outdated = [before] if before is not None and label is not None and label != before else []
    return Terms(entity=entity, label=label, description=description, add_aliases=[*(aliases or []), *outdated])


def edit(
    settings: DatabaseSettings,
    entity: ItemId,
    label: Text | None = None,
    description: Text | None = None,
    aliases: list[Text] | None = None,
) -> Found:
    if label is None and description is None and not aliases:
        raise NothingToEdit("an edit needs a label, a description or aliases")
    store = existing(settings)
    try:
        with store.transaction():
            target = changeable(store, entity)
            if store.inventoried(target) and not (label is None and description is None):
                raise PathNamed(target)
            store.apply(worker_agent(), [revised(store, target, label, description, aliases)])
            return found(store, entity)
    finally:
        store.close()
