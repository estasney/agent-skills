from sqlalchemy import CTE, select, union

from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.names import Alias


def select_names() -> CTE:
    """Each name of each entity that is not merged, with its normalized name: the label and each alias."""
    labels = select(
        Entity.id.label("entity_id"), Entity.label.label("text"), Entity.normalized_label.label("normalized_name")
    ).where(~Entity.is_merged)
    aliases = select(Alias.entity_id, Alias.text, Alias.normalized_text)
    return union(labels, aliases).cte("name")
