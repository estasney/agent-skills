from collections.abc import Collection, Sequence

from sqlalchemy import Select, Update, func, or_, select, tuple_, update
from sqlalchemy.orm import aliased, selectinload

from agent_skills_mcp.atlas.models import EntityId, ItemId, Stage
from agent_skills_mcp.atlas.tables import Entity, File, Item, Mention, Name, Range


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


def select_entities_described(pairs: Collection[tuple[str, str]]) -> Select[str, str, Entity]:
    """Each label and description that an entity has, with the entity that it leads to after merges."""
    target = aliased(Entity)
    return (
        select(Entity.label, Entity.description, target)
        .join(target, target.id == func.coalesce(Entity.merged_into_id, Entity.id))
        .where(tuple_(Entity.label, Entity.description).in_(pairs))
        .options(selectinload(target.names))
    )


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


def select_done_items(ids: Collection[ItemId]) -> Select[ItemId, Item]:
    """Each id that an item of a finished range has, with the item and its mentions."""
    return (
        select(Item.id, Item)
        .join(Range)
        .where(Item.id.in_(ids), Range.stage == Stage.done)
        .options(selectinload(Item.mentions))
    )
