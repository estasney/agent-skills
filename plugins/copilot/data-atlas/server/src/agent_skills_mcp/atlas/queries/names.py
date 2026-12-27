from sqlalchemy import Select, func, select

from agent_skills_mcp.atlas.models import EntityId
from agent_skills_mcp.atlas.tables import Entity, Name, Trigram, split_trigrams


def select_exact_names(key: str) -> Select[Name]:
    """The names that equal a folded name."""
    return select(Name).join(Entity).where(Name.key == key, Entity.merged_into_id.is_(None))


def select_similar_names(key: str, share: float, limit: int) -> Select[Name]:
    """The names that have at least a share of the trigrams of a folded name, the most alike first."""
    grams = split_trigrams(key)
    shared = func.count()
    return (
        select(Name)
        .join(Trigram)
        .join(Entity)
        .where(Trigram.gram.in_(grams), Entity.merged_into_id.is_(None))
        .group_by(Name.id)
        .having(shared >= share * len(grams))
        .order_by((shared * 1.0 / (len(grams) + Name.size - shared)).desc())
        .limit(limit)
    )


def select_candidate_entities(key: str, share: float, limit: int) -> Select[EntityId, str, str]:
    """The id, the label and the description of each entity with a similar name, the most alike first."""
    grams = split_trigrams(key)
    shared = func.count()
    alike = (
        select(Name.entity_id, (shared * 1.0 / (len(grams) + Name.size - shared)).label("likeness"))
        .join(Trigram)
        .where(Trigram.gram.in_(grams))
        .group_by(Name.id)
        .having(shared >= share * len(grams))
        .subquery()
    )
    return (
        select(Entity.id, Entity.label, Entity.description)
        .join(alike, alike.c.entity_id == Entity.id)
        .where(Entity.merged_into_id.is_(None))
        .group_by(Entity.id)
        .order_by(func.max(alike.c.likeness).desc())
        .limit(limit)
    )
