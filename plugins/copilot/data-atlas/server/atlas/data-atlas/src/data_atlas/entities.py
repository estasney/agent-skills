from pathlib import Path

from data_atlas.ranges import current, line_at, prepared
from data_atlas.store import Candidate, Closed, EntityId, Hit, Store, existing, number, rows, text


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


def where(store: Store, entity: EntityId) -> tuple[list[Mentioned], list[tuple[EntityId, str, str]]]:
    store.known(entity)
    target = store.target(entity)
    places: dict[str, str] = {}
    found: list[Mentioned] = []
    missing: list[tuple[EntityId, str, str]] = []
    for annotation, file, version, start, stored, quote in rows(
        store.connection,
        "SELECT a.id, a.file, a.version, a.start, a.line, a.exact FROM entity_mention m "
        "JOIN annotation a ON a.id = m.annotation "
        "WHERE m.entity = ? ORDER BY CAST(substr(a.file, 2) AS INTEGER), a.start, a.stop",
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


def mentions(database: Path, entities: list[EntityId]) -> list[Mentioned]:
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            found = [where(store, entity) for entity in dict.fromkeys(entities)]
    finally:
        store.close()
    if missing := [each for _, lost in found for each in lost]:
        raise NoLine(missing)
    return [each for rows_of, _ in found for each in rows_of]
