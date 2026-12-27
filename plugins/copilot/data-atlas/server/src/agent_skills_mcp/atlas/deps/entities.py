from collections.abc import Sequence

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.entities import Entity

sent_entities = CallArgument("entities")


def get_known_entities(entities: Sequence[EntityId] = sent_entities, session: Session = SessionDep) -> list[Entity]:
    """The entity that each sent id leads to after merges, in the order of the ids."""
    known = session.scalars(select(Entity).where(Entity.id.in_(entities)))
    targets = {entity.id: entity.merge_target for entity in known}
    if unknown := [each for each in entities if each not in targets]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return [targets[each] for each in entities]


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
