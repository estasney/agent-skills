from collections.abc import Collection, Sequence
from functools import cache

from sqlalchemy import Connection, Select, column, exists, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.names import normalize, normalize_words, split_trigrams, split_words
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.queries.trigrams import build_similar_select
from agent_skills_mcp.atlas.records import Closed, EntityId, build_worker_agent
from agent_skills_mcp.atlas.settings import SearchSettings
from agent_skills_mcp.atlas.terms import list_names, read_descriptions, read_labels
from agent_skills_mcp.atlas.vocabulary import is_in_scope


class Candidate(Closed):
    id: EntityId
    label: str | None
    description: str | None


class Hit(Closed):
    id: EntityId
    label: str | None
    description: str | None
    match: str


def build_any_query(words: list[str]) -> str:
    return " OR ".join(f'"{word}"' for word in words)


@cache
def build_unmentioned_select() -> Select[str]:
    return select(orm.Change.entity).where(
        orm.Change.entity.in_(build_set("entities", str)),
        orm.Change.seq == 1,
        orm.Change.agent == build_worker_agent(),
        ~exists().where(orm.EntityMention.entity == orm.Change.entity),
    )


def find_findable(connection: Connection, entities: Collection[EntityId]) -> set[EntityId]:
    in_scope = {each for each in entities if is_in_scope(each)}
    if not in_scope:
        return in_scope
    return in_scope.difference(connection.scalars(build_unmentioned_select(), {"entities": list(in_scope)}).all())


def find_candidates(
    connection: Connection, names: Collection[str], settings: SearchSettings
) -> dict[str, list[Candidate]]:
    similar = {name: list(find_similar(connection, name, settings)) for name in names}
    entities = {entity for found in similar.values() for entity in found}
    labels = read_labels(connection, entities)
    descriptions = read_descriptions(connection, entities)
    return {
        name: [Candidate(id=entity, label=labels.get(entity), description=descriptions.get(entity)) for entity in found]
        for name, found in similar.items()
    }


def find_exact(connection: Connection, name: str) -> dict[EntityId, str]:
    held = connection.execute(
        select(orm.TermName.entity, orm.TermName.name)
        .where(orm.TermName.key == normalize(name))
        .order_by(build_number_order(orm.TermName.entity))
    ).all()
    findable = find_findable(connection, [entity for entity, _ in held])
    names = list_names(connection, findable)
    return {
        entity: next(each for each in names[entity] if normalize(each) == normalize(name))
        for entity in dict.fromkeys(entity for entity, _ in held)
        if entity in findable
    }


def search_names(connection: Connection, name: str, settings: SearchSettings) -> list[Hit]:
    found = find_exact(connection, name) or match_similar(connection, name, settings)
    labels = read_labels(connection, found)
    descriptions = read_descriptions(connection, found)
    return [
        Hit(id=entity, label=labels.get(entity), description=descriptions.get(entity), match=match)
        for entity, match in found.items()
    ]


def match_similar(connection: Connection, name: str, settings: SearchSettings) -> dict[EntityId, str]:
    similar = find_similar(connection, name, settings)
    names = list_names(connection, similar)
    return {
        entity: next(each for each in names[entity] if normalize_words(each) == key) for entity, key in similar.items()
    }


def find_matching(
    connection: Connection, table: type[orm.TermWords | orm.TermGrams], words: list[str]
) -> list[tuple[EntityId, str]]:
    if not words:
        return []
    return list(
        connection.execute(
            select(table.entity, table.key)
            .where(column(table.__tablename__).op("MATCH")(build_any_query(words)))
            .order_by(table.rank)
        ).all()
    )


def find_same(connection: Connection, key: str) -> list[tuple[EntityId, str]]:
    return list(
        connection.execute(
            select(orm.Term.entity, orm.Term.key)
            .where(orm.Term.key == key)
            .order_by(build_number_order(orm.Term.entity))
        )
    )


def find_similar(connection: Connection, name: str, settings: SearchSettings) -> dict[EntityId, str]:
    limit = settings.candidate_limit
    key, split = normalize_words(name), split_words(name)
    first = [*find_same(connection, key), *find_matching(connection, orm.TermWords, split)]
    found = take_first(first, find_findable(connection, [entity for entity, _ in first]), {}, limit)
    if len(found) == limit:
        return found
    containing = find_matching(connection, orm.TermGrams, [word for word in split if len(word) >= 3])
    near = [*containing, *find_by_trigrams(connection, key, settings.trigram_threshold)]
    return take_first(near, find_findable(connection, [entity for entity, _ in near]), found, limit)


def take_first(
    found: Sequence[tuple[EntityId, str]], findable: set[EntityId], earlier: dict[EntityId, str], limit: int
) -> dict[EntityId, str]:
    kept = {**earlier}
    for entity, key in found:
        if len(kept) == limit:
            break
        if entity not in kept and entity in findable:
            kept[entity] = key
    return kept


def find_by_trigrams(connection: Connection, key: str, threshold: float) -> list[tuple[EntityId, str]]:
    return list(connection.execute(build_similar_select(split_trigrams(key), threshold)))
