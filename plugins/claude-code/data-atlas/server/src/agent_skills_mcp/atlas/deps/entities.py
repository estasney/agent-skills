from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.entities.known import KnownEntity
from agent_skills_mcp.atlas.models.changes import SentEntity
from agent_skills_mcp.atlas.models.entities import SentEntities
from agent_skills_mcp.atlas.tables.entities import Entity

sent_entities = CallArgument("entities")
sent_entity = CallArgument("entity")


def get_known_entities(entities: SentEntities = sent_entities, session: Session = SessionDep) -> list[KnownEntity]:
    """The redirect target of each sent id, in the order of the ids."""
    sent = {entity.id: entity for entity in session.scalars(select(Entity).where(Entity.id.in_(entities)))}
    if unknown := [each for each in entities if each not in sent]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return [
        KnownEntity(entity=sent[each].redirect_target, redirected_from=each if sent[each].is_merged else None)
        for each in entities
    ]


def get_known_entity(entity_id: SentEntity = sent_entity, session: Session = SessionDep) -> Entity:
    """The redirect target of the sent id."""
    match session.get(Entity, entity_id):
        case None:
            raise ToolError(f"{entity_id} is not an entity")
        case known_entity:
            return known_entity.redirect_target


KnownEntitiesDep = Depends(get_known_entities)
KnownEntityDep = Depends(get_known_entity)
