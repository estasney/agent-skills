from collections.abc import Collection

from sqlalchemy import Integer, Select, String, column, func, select, values

from agent_skills_mcp.atlas.models import EntityId
from agent_skills_mcp.atlas.tables import Entity, Name, Trigram, split_trigrams


def select_entities_with_name(key: str) -> Select[EntityId, str, str, str]:
    """The id, the label and the description of each entity with a name that equals a folded name, and that name."""
    return (
        select(Entity.id, Entity.label, Entity.description, func.min(Name.text))
        .join(Name)
        .where(Name.key == key, Entity.merged_into_id.is_(None))
        .group_by(Entity.id)
    )


def select_entities_with_similar_names(
    keys: Collection[str], share: float, limit: int
) -> Select[str, EntityId, str, str, str]:
    """
    For each folded name: the name, then the id, the label and the description of each entity with a similar name,
    and that name. A name is similar when it has at least a share of the trigrams of the folded name.
    Each folded name has at most `limit` entities, the most alike first. At least one folded name has a trigram.
    """
    sought = (
        values(column("key", String), column("gram", String), column("size", Integer), name="sought")
        .data(
            [(key, gram, len(grams)) for key, grams in ((key, split_trigrams(key)) for key in keys) for gram in grams]
        )
        .cte()
    )
    shared = func.count()
    likeness = (shared * 1.0 / (sought.c.size + Name.size - shared)).label("likeness")
    names = (
        select(sought.c.key, Name.entity_id, Name.text, likeness)
        .join_from(sought, Trigram, Trigram.gram == sought.c.gram)
        .join(Name, Name.id == Trigram.name_id)
        .join(Entity, Entity.id == Name.entity_id)
        .where(Entity.merged_into_id.is_(None))
        .group_by(sought.c.key, Name.id)
        .having(shared >= share * sought.c.size)
        .subquery()
    )
    best_name = func.row_number().over(partition_by=(names.c.key, names.c.entity_id), order_by=names.c.likeness.desc())
    entities = select(names, best_name.label("name_rank")).subquery()
    rank = func.row_number().over(partition_by=entities.c.key, order_by=entities.c.likeness.desc())
    ranked = select(entities, rank.label("rank")).where(entities.c.name_rank == 1).subquery()
    return (
        select(ranked.c.key, Entity.id, Entity.label, Entity.description, ranked.c.text)
        .join(Entity, Entity.id == ranked.c.entity_id)
        .where(ranked.c.rank <= limit)
        .order_by(ranked.c.key, ranked.c.rank)
    )
