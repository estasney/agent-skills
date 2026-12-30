from sqlalchemy import Select, select

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.search.names import select_names
from agent_skills_mcp.atlas.tables.entities import Entity


def select_entities_named(normalized_name: NormalizedName) -> Select[EntityId, str, str, str]:
    """Each entity with a name that has this normalized name, and that name."""
    name = select_names()
    return (
        select(Entity.id, Entity.label, Entity.description, name.c.text.label("name"))
        .join(name, name.c.entity_id == Entity.id)
        .where(name.c.normalized_name == normalized_name)
    )
