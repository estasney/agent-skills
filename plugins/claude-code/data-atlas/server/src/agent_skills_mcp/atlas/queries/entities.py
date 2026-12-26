from collections.abc import Sequence

from sqlalchemy import Select, func, select
from sqlalchemy.orm import aliased, selectinload

from agent_skills_mcp.atlas.models import EntityId, ItemId
from agent_skills_mcp.atlas.tables import Entity, File, Item, Mention, Range


def select_merge_targets(ids: Sequence[EntityId]) -> Select[EntityId, Entity]:
    """Each id that an entity has, with the entity that the id leads to after merges."""
    target = aliased(Entity)
    return (
        select(Entity.id, target)
        .join(target, target.id == func.coalesce(Entity.merged_into_id, Entity.id))
        .where(Entity.id.in_(ids))
        .options(selectinload(target.names), selectinload(target.files))
    )


def select_entity_mentions(entities: Sequence[EntityId]) -> Select[EntityId, ItemId, str, int, str]:
    """The entity, the item, the file path, the line and the quote of each mention of the entities."""
    return (
        select(Entity.id, Item.id, File.path, Mention.line, Mention.quote)
        .join_from(Mention, Item)
        .join(Entity, Entity.id == Item.entity_id)
        .join(Range, Range.id == Item.range_id)
        .join(File, File.id == Range.file_id)
        .where(Entity.id.in_(entities))
        .order_by(Entity.id, File.path, Mention.line)
    )
