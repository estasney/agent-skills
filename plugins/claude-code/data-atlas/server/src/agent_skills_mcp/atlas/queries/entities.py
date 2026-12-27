from collections.abc import Collection

from sqlalchemy import Update, func, or_, select, update
from sqlalchemy.orm import aliased

from agent_skills_mcp.atlas.models import EntityId
from agent_skills_mcp.atlas.tables import Entity, File, Item, Name


def list_merge_statements(kept: EntityId, others: Collection[EntityId]) -> tuple[Update, ...]:
    """
    The statements of a merge into the kept entity.
    Each id that led to another entity leads to the kept one. The kept entity gets the items, the files and the names
    of the others. It gets one name for each text that it does not have.
    """
    theirs, own = aliased(Name), aliased(Name)
    one_per_text = select(func.min(theirs.id)).where(theirs.entity_id.in_(others)).group_by(theirs.text)
    texts_of_kept = select(own.text).where(own.entity_id == kept)
    return (
        update(Entity).where(or_(Entity.id.in_(others), Entity.merged_into_id.in_(others))).values(merged_into_id=kept),
        update(Item).where(Item.entity_id.in_(others)).values(entity_id=kept),
        update(File).where(File.entity_id.in_(others)).values(entity_id=kept),
        update(Name).where(Name.id.in_(one_per_text), Name.text.not_in(texts_of_kept)).values(entity_id=kept),
    )
