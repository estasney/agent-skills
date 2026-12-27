from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import Integer, Select, String, column, func, select, values
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables import Entity, Name, Trigram, fold_name, split_trigrams


@dataclass(frozen=True)
class SimilarEntity:
    """An entity with a name like a sought folded name. `key` is the sought name and `name` is the name of the entity."""

    key: str
    entity: Entity
    name: str


def select_similar_entities(keys: Collection[str], share: float, limit: int) -> Select[str, Entity, str]:
    """
    For each folded name: the name, each entity with a name like it, and that name of the entity.
    A name is like a folded name when it has at least a share of the trigrams of the folded name.
    Each folded name has at most `limit` entities, the most alike first. At least one folded name has a trigram.
    """
    sought = (
        values(column("key", String), column("gram", String), column("size", Integer), name="sought")
        .data([(key, gram, len(grams)) for key in keys for grams in [split_trigrams(key)] for gram in grams])
        .cte()
    )
    shared = func.count()
    likeness = shared * 1.0 / (sought.c.size + Name.size - shared)
    alike = (
        select(sought.c.key, Name.entity_id, Name.text, likeness.label("likeness"))
        .join_from(sought, Trigram, Trigram.gram == sought.c.gram)
        .join(Trigram.name)
        .group_by(sought.c.key, Name.id)
        .having(shared >= share * sought.c.size)
        .cte("alike")
    )
    among_names_of_entity = func.row_number().over(
        partition_by=(alike.c.key, alike.c.entity_id), order_by=alike.c.likeness.desc()
    )
    names = select(alike, among_names_of_entity.label("place")).cte("names")
    among_entities = func.row_number().over(partition_by=names.c.key, order_by=names.c.likeness.desc())
    closest = (
        select(names.c.key, names.c.entity_id, names.c.text, among_entities.label("place"))
        .where(names.c.place == 1)
        .cte("closest")
    )
    return (
        select(closest.c.key, Entity, closest.c.text)
        .join(Entity, Entity.id == closest.c.entity_id)
        .where(closest.c.place <= limit)
        .order_by(closest.c.key, closest.c.place)
    )


def find_similar_entities(session: Session, settings: Settings, keys: Collection[str]) -> list[SimilarEntity]:
    """The entities with a name like each folded name, in the order of the names, the most alike first."""
    if not any(split_trigrams(key) for key in keys):
        return []
    similar = select_similar_entities(keys, settings.similarity, settings.candidate_limit)
    return [SimilarEntity(*row) for row in session.execute(similar)]


def search_entities_by_name(session: Session, settings: Settings, search: str) -> list[models.SearchHit]:
    """The entities with this name. When no entity has it, the entities with a similar name, the most alike first."""
    key = fold_name(search)
    named = select(Entity, Name.text).join(Entity.names).where(Name.key == key)
    exact = [
        models.SearchHit(id=entity.id, label=entity.label, description=entity.description, match=name)
        for entity, name in session.execute(named)
    ]
    return exact or [
        models.SearchHit(
            id=similar.entity.id, label=similar.entity.label, description=similar.entity.description, match=similar.name
        )
        for similar in find_similar_entities(session, settings, [key])
    ]
