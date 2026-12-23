from collections.abc import Sequence
from functools import cache

from sqlalchemy import Connection, Select, bindparam, column, exists, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.names import normalize, normalize_words, split_trigrams, split_words
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.trigrams import build_similar_select
from agent_skills_mcp.atlas.records import Closed, EntityId, build_worker_agent
from agent_skills_mcp.atlas.settings import SearchSettings
from agent_skills_mcp.atlas.terms import list_names, read_description, read_label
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
def build_unmentioned_select() -> Select[bool]:
    return select(
        exists().where(
            orm.Change.entity == bindparam("entity"),
            orm.Change.seq == 1,
            orm.Change.agent == build_worker_agent(),
            ~exists().where(orm.EntityMention.entity == orm.Change.entity),
        )
    )


def is_findable(connection: Connection, entity: str) -> bool:
    return is_in_scope(entity) and not connection.execute(build_unmentioned_select(), {"entity": entity}).scalar_one()


def find_candidates(connection: Connection, name: str, settings: SearchSettings) -> list[Candidate]:
    return [
        Candidate(id=entity, label=read_label(connection, entity), description=read_description(connection, entity))
        for entity in find_similar(connection, name, settings)
    ]


def find_exact(connection: Connection, name: str) -> dict[EntityId, str]:
    found: dict[EntityId, str] = {}
    for entity, held in connection.execute(
        select(orm.TermName.entity, orm.TermName.name)
        .where(orm.TermName.key == normalize(name))
        .order_by(build_number_order(orm.TermName.entity))
    ).all():
        if is_findable(connection, entity):
            found.setdefault(entity, held)
    return {
        entity: next(each for each in list_names(connection, entity) if normalize(each) == normalize(held))
        for entity, held in found.items()
    }


def search_names(connection: Connection, name: str, settings: SearchSettings) -> list[Hit]:
    found = find_exact(connection, name) or {
        entity: next(each for each in list_names(connection, entity) if normalize_words(each) == key)
        for entity, key in find_similar(connection, name, settings).items()
    }
    return [
        Hit(
            id=entity,
            label=read_label(connection, entity),
            description=read_description(connection, entity),
            match=match,
        )
        for entity, match in found.items()
    ]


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
        )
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
    found = take_first(
        connection, [*find_same(connection, key), *find_matching(connection, orm.TermWords, split)], {}, limit
    )
    if len(found) == limit:
        return found
    containing = find_matching(connection, orm.TermGrams, [word for word in split if len(word) >= 3])
    near = find_by_trigrams(connection, key, settings.trigram_threshold)
    return take_first(connection, [*containing, *near], found, limit)


def take_first(
    connection: Connection, found: Sequence[tuple[EntityId, str]], earlier: dict[EntityId, str], limit: int
) -> dict[EntityId, str]:
    kept = {**earlier}
    for entity, key in found:
        if len(kept) == limit:
            break
        if entity not in kept and is_findable(connection, entity):
            kept[entity] = key
    return kept


def find_by_trigrams(connection: Connection, key: str, threshold: float) -> list[tuple[EntityId, str]]:
    return list(connection.execute(build_similar_select(split_trigrams(key), threshold)))
