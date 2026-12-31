from sqlalchemy import update
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.changes import VerifiedChangeDep
from agent_skills_mcp.atlas.deps.entities import KnownEntityDep
from agent_skills_mcp.atlas.deps.merges import EntitiesToMerge, EntitiesToMergeDep
from agent_skills_mcp.atlas.entities.edit import VerifiedChange, store_change
from agent_skills_mcp.atlas.models.entities import EntitiesMerged, EntityEdited
from agent_skills_mcp.atlas.tables.entities import Entity


def merge_entities(
    entities_to_merge: EntitiesToMerge = EntitiesToMergeDep,
    session: Session = SessionDep,
) -> EntitiesMerged:
    """
    Merge entities that are the same thing.
    The lowest id stays. The others redirect to it.
    """
    session.execute(
        update(Entity)
        .where(Entity.id.in_(entities_to_merge.merged_entities))
        .values(merged_into_id=entities_to_merge.kept_entity)
    )
    session.commit()
    return EntitiesMerged.model_validate(entities_to_merge, from_attributes=True)


def edit_entity(
    known_entity: Entity = KnownEntityDep,
    verified_change: VerifiedChange = VerifiedChangeDep,
    session: Session = SessionDep,
) -> EntityEdited:
    """
    Change one thing of an entity: label, description, aliases or file links.
    Link a file that is the entity or is about it.
    """
    store_change(session, known_entity.id, verified_change)
    session.commit()
    return EntityEdited(edited_entity=known_entity.id)
