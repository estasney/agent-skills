from collections.abc import Iterable

from sqlalchemy import CTE, select, union
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.names import normalize_name, split_trigrams
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.names import Alias, NormalizedName, Trigram


def select_names() -> CTE:
    """Each name of each entity that is not merged, with its normalized name: the label and each alias."""
    labels = select(Entity.id.label("entity_id"), Entity.label.label("text"), Entity.key).where(~Entity.is_merged)
    aliases = select(Alias.entity_id, Alias.text, Alias.key)
    return union(labels, aliases).cte("name")


def index_names(session: Session, entities: Iterable[Entity]) -> None:
    """
    Search knows the normalized name of each name of the entities from now on.
    A normalized name that it knows stays as it is.
    """
    grams = {key: split_trigrams(key) for entity in entities for key in map(normalize_name, entity.names)}
    normalized_names = [{"key": key, "size": len(grams_of_key)} for key, grams_of_key in grams.items()]
    trigrams = [{"key": key, "gram": gram} for key, grams_of_key in grams.items() for gram in grams_of_key]
    for table, rows in ((NormalizedName, normalized_names), (Trigram, trigrams)):
        if rows:
            session.execute(sqlite_insert(table).on_conflict_do_nothing(), rows)
