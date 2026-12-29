from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import Integer, Select, String, column, func, select, values
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedName, split_trigrams
from agent_skills_mcp.atlas.search.names import select_names
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.names import Trigram, TrigramCount


@dataclass(frozen=True)
class SimilarEntity:
    """An entity with a name like a sought normalized name. `key` is the sought name. `name` is the name alike."""

    key: NormalizedName
    id: EntityId
    label: str
    description: str
    name: str


def select_similar_entities(
    keys: Collection[NormalizedName], share: float, limit: int
) -> Select[NormalizedName, EntityId, str, str, str]:
    """
    For each normalized name: the name, each entity with a name like it, and that name of the entity.
    A name is like a normalized name when it has at least `share` of the trigrams of that one.
    """
    sought = (
        values(column("key", String), column("gram", String), column("count", Integer), name="sought")
        .data([(key, gram, len(grams)) for key in keys for grams in [split_trigrams(key)] for gram in grams])
        .cte()
    )
    shared = func.count()
    likeness = shared * 1.0 / (sought.c.count + TrigramCount.count - shared)
    alike = (
        select(sought.c.key, TrigramCount.key.label("normalized_name"), likeness.label("likeness"))
        .join_from(sought, Trigram, Trigram.gram == sought.c.gram)
        .join(Trigram.trigram_count)
        .group_by(sought.c.key, TrigramCount.key)
        .having(shared >= share * sought.c.count)
        .cte("alike")
    )
    name = select_names()
    among_names_of_entity = func.row_number().over(
        partition_by=(alike.c.key, name.c.entity_id), order_by=alike.c.likeness.desc()
    )
    names = (
        select(alike.c.key, name.c.entity_id, name.c.text, alike.c.likeness, among_names_of_entity.label("place"))
        .join_from(alike, name, name.c.key == alike.c.normalized_name)
        .cte("names")
    )
    among_entities = func.row_number().over(partition_by=names.c.key, order_by=names.c.likeness.desc())
    closest = (
        select(names.c.key, names.c.entity_id, names.c.text, among_entities.label("place"))
        .where(names.c.place == 1)
        .cte("closest")
    )
    return (
        select(closest.c.key, Entity.id, Entity.label, Entity.description, closest.c.text)
        .join(Entity, Entity.id == closest.c.entity_id)
        .where(closest.c.place <= limit)
        .order_by(closest.c.key, closest.c.place)
    )


def find_similar_entities(
    session: Session, settings: Settings, keys: Collection[NormalizedName]
) -> list[SimilarEntity]:
    """The entities with a name like each normalized name, in the order of the names, the most alike first."""
    if not any(split_trigrams(key) for key in keys):
        return []
    similar = select_similar_entities(keys, settings.similarity, settings.candidate_limit)
    return [SimilarEntity(*row) for row in session.execute(similar)]
