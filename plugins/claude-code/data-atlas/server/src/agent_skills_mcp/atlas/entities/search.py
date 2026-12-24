from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, NotNullable, Row, Select, column, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities.names import (
    find_targets,
    normalize,
    normalize_words,
    split_trigrams,
    split_words,
)
from agent_skills_mcp.atlas.errors.entities import UnknownEntity
from agent_skills_mcp.atlas.models.entities import Candidate, Found, Hit, Mentioned
from agent_skills_mcp.atlas.queries.entities import select_findable_names
from agent_skills_mcp.atlas.queries.places import join_places
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.queries.trigrams import build_similar_select
from agent_skills_mcp.atlas.settings import SearchSettings


@dataclass(frozen=True)
class Terms:
    label: str
    description: str
    aliases: list[str]

    def list_names(self) -> list[str]:
        return [self.label, *self.aliases]


def search_names(connection: Connection, settings: SearchSettings, name: str) -> list[Hit]:
    key = normalize(name)
    exact = list(
        dict.fromkeys(
            entity
            for entity, _ in connection.execute(
                select_findable_names().where(orm.Name.key == key).order_by(orm.Name.entity)
            )
        )
    )
    similar = {} if exact else find_similar(connection, settings, name)
    terms = read_terms(connection, [*exact, *similar])
    matches = {
        **{entity: next(each for each in terms[entity].list_names() if normalize(each) == key) for entity in exact},
        **{
            entity: next(each for each in terms[entity].list_names() if normalize_words(each) == words)
            for entity, words in similar.items()
        },
    }
    return [
        Hit(id=entity, label=terms[entity].label, description=terms[entity].description, match=match)
        for entity, match in matches.items()
    ]


def find_candidates(
    connection: Connection, settings: SearchSettings, names: Collection[str]
) -> dict[str, list[Candidate]]:
    similar = {name: find_similar(connection, settings, name) for name in names}
    terms = read_terms(connection, {entity for found in similar.values() for entity in found})
    return {
        name: [
            Candidate(id=entity, label=terms[entity].label, description=terms[entity].description) for entity in found
        ]
        for name, found in similar.items()
    }


def find_similar(connection: Connection, settings: SearchSettings, name: str) -> dict[int, str]:
    found: dict[int, str] = {}
    for names in build_similar_selects(name, settings.trigram_threshold):
        for entity, words in connection.execute(names):
            found.setdefault(entity, words)
            if len(found) == settings.candidate_limit:
                return found
    return found


def build_similar_selects(name: str, threshold: float) -> list[Select[int, str]]:
    words = normalize_words(name)
    stems = split_words(name)
    parts = [each for each in stems if len(each) >= 3]
    return [
        select_findable_names().where(orm.Name.words == words).order_by(orm.Name.entity),
        *([build_match_select(orm.NameWords, stems)] if stems else []),
        *([build_match_select(orm.NameGrams, parts)] if parts else []),
        build_similar_select(split_trigrams(words), threshold),
    ]


def build_match_select(table: type[orm.NameWords | orm.NameGrams], words: Sequence[str]) -> Select[int, str]:
    wanted = " OR ".join(f'"{word}"' for word in words)
    return (
        select_findable_names()
        .join(table, table.rowid == orm.Name.id)
        .where(column(table.__tablename__).op("MATCH")(wanted))
        .order_by(table.rank, orm.Name.id)
    )


def read_terms(connection: Connection, entities: Collection[int]) -> dict[int, Terms]:
    terms: dict[int, Terms] = {}
    for entity, label, description, name in connection.execute(
        select(orm.Entity.id, orm.Entity.label, orm.Entity.description, orm.Name.name)
        .join(orm.Name, orm.Name.entity == orm.Entity.id)
        .where(orm.Entity.id.in_(build_set("entities", list[int])))
        .order_by(orm.Entity.id, orm.Name.name),
        {"entities": list(entities)},
    ):
        held = terms.setdefault(entity, Terms(label=label, description=description, aliases=[]))
        if name != label:
            held.aliases.append(name)
    return terms


def read_entities(connection: Connection, entities: Sequence[int]) -> list[Found]:
    targets = require_known(connection, entities)
    terms = read_terms(connection, targets.values())
    return [
        Found(
            id=target,
            redirected_from=None if target == entity else entity,
            label=terms[target].label,
            description=terms[target].description,
            aliases=terms[target].aliases,
        )
        for entity in entities
        for target in [targets[entity]]
    ]


def read_mentions(connection: Connection, entities: Sequence[int]) -> list[Mentioned]:
    targets = require_known(connection, entities)
    places: dict[int, list[Row[int, int, str, int, str]]] = {target: [] for target in targets.values()}
    for row in connection.execute(
        select(NotNullable(orm.Item.entity), orm.Item.id, orm.File.path, orm.Mention.line, orm.Mention.quote)
        .select_from(join_places())
        .join(orm.Chunk, orm.Chunk.id == orm.Item.chunk)
        .join(orm.Version, orm.Version.id == orm.Chunk.version)
        .join(orm.File, orm.File.entity == orm.Version.file)
        .where(orm.Item.entity.in_(build_set("entities", list[int])))
        .order_by(orm.File.entity, orm.Mention.start, orm.Mention.stop, orm.Mention.id),
        {"entities": list(places)},
    ):
        places[row.entity].append(row)
    return [
        Mentioned(
            entity=target,
            redirected_from=None if target == entity else entity,
            item=row.id,
            file=row.path,
            line=row.line,
            quote=row.quote,
        )
        for entity in dict.fromkeys(entities)
        for target in [targets[entity]]
        for row in places[target]
    ]


def require_known(connection: Connection, entities: Sequence[int]) -> dict[int, int]:
    targets = find_targets(connection, entities)
    for entity in entities:
        if entity not in targets:
            raise UnknownEntity(entity)
    return targets
