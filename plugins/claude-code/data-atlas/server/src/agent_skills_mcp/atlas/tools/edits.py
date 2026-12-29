from sqlalchemy import update
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.changes import VerifiedChangeDep
from agent_skills_mcp.atlas.deps.entities import KnownEntityDep
from agent_skills_mcp.atlas.deps.merges import EntitiesToMerge, EntitiesToMergeDep
from agent_skills_mcp.atlas.entities.edit import VerifiedChange, store_change
from agent_skills_mcp.atlas.entities.known import read_found_entity
from agent_skills_mcp.atlas.models.entities import FoundEntity
from agent_skills_mcp.atlas.tables.entities import Entity


def merge_entities(
    entities_to_merge: EntitiesToMerge = EntitiesToMergeDep,
    session: Session = SessionDep,
) -> FoundEntity:
    """
    Merge entities that are the same thing.
    The entity with the lowest id is kept and every other id redirects to it.
    The kept entity gets the mentions and the linked files of the others.
    Their labels and their aliases become aliases of the kept entity.
    The reply is the kept entity.
    """
    session.execute(
        update(Entity).where(Entity.id.in_(entities_to_merge.merged)).values(merged_into_id=entities_to_merge.kept)
    )
    kept = read_found_entity(session, entities_to_merge.kept)
    session.commit()
    return kept


def edit_entity(
    known_entity: Entity = KnownEntityDep,
    verified_change: VerifiedChange = VerifiedChangeDep,
    session: Session = SessionDep,
) -> FoundEntity:
    """
    Change the label or the description of an entity, add aliases, or link and unlink files of the inventory.
    Link a file when the entity is that file or the file is the document about the entity.
    A change that the database refuses fails the call, and the error says why.
    The reply is the entity after the change.
    """
    store_change(session, known_entity.id, verified_change)
    edited = read_found_entity(session, known_entity.id)
    session.commit()
    return edited
