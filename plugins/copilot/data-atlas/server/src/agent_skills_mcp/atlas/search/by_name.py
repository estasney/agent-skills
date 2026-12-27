from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.entities import SearchHit
from agent_skills_mcp.atlas.search.names import select_names
from agent_skills_mcp.atlas.search.similar import find_similar_entities
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.names import fold_name


def select_entities_named(key: str) -> Select[Entity, str]:
    """Each entity with a name of this spelling, and that name."""
    name = select_names()
    return select(Entity, name.c.text).join(name, name.c.entity_id == Entity.id).where(name.c.key == key)


def search_entities_by_name(session: Session, settings: Settings, search: str) -> list[SearchHit]:
    """The entities with this name. When no entity has it, the entities with a similar name, the most alike first."""
    key = fold_name(search)
    exact = [
        SearchHit(id=entity.id, label=entity.label, description=entity.description, match=name)
        for entity, name in session.execute(select_entities_named(key))
    ]
    return exact or [
        SearchHit(
            id=similar.entity.id, label=similar.entity.label, description=similar.entity.description, match=similar.name
        )
        for similar in find_similar_entities(session, settings, [key])
    ]
