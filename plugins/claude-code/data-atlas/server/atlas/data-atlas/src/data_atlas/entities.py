from pathlib import Path

from data_atlas.store import Candidate, Closed, EntityId, Store


class Found(Closed):
    id: EntityId
    redirected_from: EntityId | None = None
    label: str | None
    description: str | None
    aliases: list[str]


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


def existing(database: Path) -> Store:
    if not database.is_file():
        raise FileNotFoundError(f"no database at {database}")
    return Store(database)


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
