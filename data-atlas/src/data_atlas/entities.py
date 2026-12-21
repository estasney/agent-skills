from pathlib import Path

from data_atlas.ranges import prepared
from data_atlas.store import Candidate, Closed, EntityId, Hit, Store, existing, number, rows, text


class Found(Closed):
    id: EntityId
    redirected_from: EntityId | None = None
    label: str | None
    description: str | None
    aliases: list[str]


class Mentioned(Closed):
    entity: EntityId
    redirected_from: EntityId | None = None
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


def lookup(database: Path, entities: list[EntityId]) -> list[Found]:
    store = existing(database)
    try:
        return [found(store, entity) for entity in entities]
    finally:
        store.close()


def candidates(database: Path, name: str, limit: int = 10) -> list[Candidate]:
    store = existing(database)
    try:
        return store.candidates(name, limit)
    finally:
        store.close()


def search(database: Path, name: str, limit: int = 10) -> list[Hit]:
    store = existing(database)
    try:
        return store.search(name, limit)
    finally:
        store.close()


def where(store: Store, entity: EntityId) -> list[Mentioned]:
    store.known(entity)
    target = store.target(entity)
    places: dict[str, str] = {}
    found: list[Mentioned] = []
    for file, line, quote in rows(
        store.connection,
        "SELECT a.file, a.line, a.exact FROM entity_mention m JOIN annotation a ON a.id = m.annotation "
        "WHERE m.entity = ? ORDER BY CAST(substr(a.file, 2) AS INTEGER), a.start, a.stop",
        target,
    ):
        held = text(file)
        if held not in places:
            places[held] = str(store.place(held) or store.label(held) or held)
        found.append(
            Mentioned(
                entity=target,
                redirected_from=None if target == entity else entity,
                file=places[held],
                line=number(line),
                quote=text(quote),
            )
        )
    return found


def mentions(database: Path, entities: list[EntityId]) -> list[Mentioned]:
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            return [each for entity in dict.fromkeys(entities) for each in where(store, entity)]
    finally:
        store.close()
