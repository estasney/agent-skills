from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, NotNullable, Row, Select, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities.names import (
    find_targets,
    normalize,
    normalize_words,
    split_trigrams,
    split_words,
)
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.models.entities import Candidate, Found, Hit, Mentioned
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.queries.names import Sought, select_candidates, select_hits
from agent_skills_mcp.atlas.queries.places import join_places
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.settings import Settings


@dataclass(frozen=True)
class Terms:
    label: str
    description: str
    aliases: list[str]


def search_names(connection: Connection, settings: Settings, name: str) -> list[Hit]:
    return [
        Hit(id=entity, label=label, description=description, match=match)
        for _, entity, label, description, match in find_names(connection, settings, select_hits(), [name])
    ]


def find_candidates(connection: Connection, settings: Settings, names: Collection[str]) -> dict[str, list[Candidate]]:
    found: dict[str, list[Candidate]] = {name: [] for name in names}
    for name, entity, label, description, _ in find_names(connection, settings, select_candidates(), names):
        found[name].append(Candidate(id=entity, label=label, description=description))
    return found


def find_names(
    connection: Connection, settings: Settings, first_names: Select[str, int, str, str, str], names: Collection[str]
) -> Sequence[Row[str, int, str, str, str]]:
    return connection.execute(
        first_names,
        {
            "sought": [describe_sought(name) for name in names],
            "threshold": settings.trigram_threshold,
            "limit": settings.candidate_limit,
        },
    ).all()


def describe_sought(name: str) -> Sought:
    words = normalize_words(name)
    stems = split_words(name)
    return Sought(
        name=name,
        key=normalize(name),
        words=words,
        stems=quote_words(stems),
        parts=quote_words([each for each in stems if len(each) >= 3]),
        grams=sorted(split_trigrams(words)),
    )


def quote_words(words: Sequence[str]) -> str | None:
    return " OR ".join(f'"{word}"' for word in words) or None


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
            raise Refusal(
                "entities",
                f"{Letter.ENTITY.format_id(entity)} is not an entity in the database",
                "ids of entities in the database, such as Q12",
            )
    return targets
