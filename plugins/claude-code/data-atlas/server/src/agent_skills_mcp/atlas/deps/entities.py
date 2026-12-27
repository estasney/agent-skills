from collections.abc import Sequence

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.entities.known import KnownEntity
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.entities import Entity

sent_entities = CallArgument("entities")


def get_known_entities(
    entities: Sequence[EntityId] = sent_entities, session: Session = SessionDep
) -> list[KnownEntity]:
    """
    The entity that each sent id leads to after merges, in the order of the ids.
    The entity of a merged id has that id as the id it was redirected from.
    """
    sent = {entity.id: entity for entity in session.scalars(select(Entity).where(Entity.id.in_(entities)))}
    if unknown := [each for each in entities if each not in sent]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return [
        KnownEntity(entity=sent[each].merge_target, redirected_from=each if sent[each].is_merged else None)
        for each in entities
    ]


KnownEntitiesDep = Depends(get_known_entities)
sent_entity = CallArgument("entity")


def get_known_entity(sent: EntityId = sent_entity, session: Session = SessionDep) -> Entity:
    """The entity that the sent id leads to after merges."""
    match session.get(Entity, sent):
        case None:
            raise ToolError(f"{sent} is not an entity")
        case known:
            return known.merge_target


KnownEntityDep = Depends(get_known_entity)
