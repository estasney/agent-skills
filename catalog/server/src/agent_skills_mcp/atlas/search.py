from collections.abc import Collection, Iterable
from dataclasses import dataclass

from sqlalchemy import CTE, Integer, Select, String, column, func, select, union, values
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables import Alias, Entity, Spelling, Trigram, fold_name, split_trigrams


@dataclass(frozen=True)
class SimilarEntity:
    """An entity with a name like a sought folded name. `key` is the sought name and `name` is the name of the entity."""

    key: str
    entity: Entity
    name: str


def index_names(session: Session, entities: Iterable[Entity]) -> None:
    """Search knows the spelling of each name of the entities from now on. A spelling that it knows stays as it is."""
    grams = {key: split_trigrams(key) for entity in entities for key in map(fold_name, entity.names)}
    spellings = [{"key": key, "size": len(grams_of_key)} for key, grams_of_key in grams.items()]
    trigrams = [{"key": key, "gram": gram} for key, grams_of_key in grams.items() for gram in grams_of_key]
    for table, rows in ((Spelling, spellings), (Trigram, trigrams)):
        if rows:
            session.execute(sqlite_insert(table).on_conflict_do_nothing(), rows)


def select_names() -> CTE:
    """Each name of each entity that is not merged, with its spelling: the label and each alias."""
    labels = select(Entity.id.label("entity_id"), Entity.label.label("text"), Entity.key).where(~Entity.is_merged)
    aliases = select(Alias.entity_id, Alias.text, Alias.key)
    return union(labels, aliases).cte("name")


def select_entities_named(key: str) -> Select[Entity, str]:
    """Each entity with a name of this spelling, and that name."""
    name = select_names()
    return select(Entity, name.c.text).join(name, name.c.entity_id == Entity.id).where(name.c.key == key)


def select_similar_entities(keys: Collection[str], share: float, limit: int) -> Select[str, Entity, str]:
    """
    For each folded name: the name, each entity with a name like it, and that name of the entity.
    A name is like a folded name when its spelling has at least a share of the trigrams of the folded name.
    Each folded name has at most `limit` entities, the most alike first. At least one folded name has a trigram.
    """
    sought = (
        values(column("key", String), column("gram", String), column("size", Integer), name="sought")
        .data([(key, gram, len(grams)) for key in keys for grams in [split_trigrams(key)] for gram in grams])
        .cte()
    )
    shared = func.count()
    likeness = shared * 1.0 / (sought.c.size + Spelling.size - shared)
    alike = (
        select(sought.c.key, Spelling.key.label("spelling"), likeness.label("likeness"))
        .join_from(sought, Trigram, Trigram.gram == sought.c.gram)
        .join(Trigram.spelling)
        .group_by(sought.c.key, Spelling.key)
        .having(shared >= share * sought.c.size)
        .cte("alike")
    )
    name = select_names()
    among_names_of_entity = func.row_number().over(
        partition_by=(alike.c.key, name.c.entity_id), order_by=alike.c.likeness.desc()
    )
    names = (
        select(alike.c.key, name.c.entity_id, name.c.text, alike.c.likeness, among_names_of_entity.label("place"))
        .join_from(alike, name, name.c.key == alike.c.spelling)
        .cte("names")
    )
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
    exact = [
        models.SearchHit(id=entity.id, label=entity.label, description=entity.description, match=name)
        for entity, name in session.execute(select_entities_named(key))
    ]
    return exact or [
        models.SearchHit(
            id=similar.entity.id, label=similar.entity.label, description=similar.entity.description, match=similar.name
        )
        for similar in find_similar_entities(session, settings, [key])
    ]
