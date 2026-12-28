from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.entities import FoundEntity
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.ranges import Mention


def merge_entities_into_lowest_id(session: Session, entities: Sequence[Entity]) -> FoundEntity:
    """
    The entity with the lowest id is kept. It takes the names and the files of the others, and their mentions.
    Each other id, and each id that redirected to it, redirects to the kept entity.
    """
    sent = [entity.id for entity in entities]
    kept, *others = session.scalars(select(Entity).where(Entity.id.in_(sent)).order_by(Entity.id))
    for other in others:
        other.merge_into(kept)
    gone = [other.id for other in others]
    session.execute(update(Entity).where(Entity.merged_into_id.in_(gone)).values(merged_into_id=kept.id))
    session.execute(update(Mention).where(Mention.entity_id.in_(gone)).values(entity_id=kept.id))
    return FoundEntity.model_validate(kept, from_attributes=True)
