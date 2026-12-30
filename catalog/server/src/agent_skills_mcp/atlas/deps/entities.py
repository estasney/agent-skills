from collections.abc import Sequence

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.entities.known import KnownEntity, KnownEntityId
from agent_skills_mcp.atlas.models.changes import SentEntity
from agent_skills_mcp.atlas.models.entities import SentEntities
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.entities import Entity

sent_entities = CallArgument("entities")
sent_entity = CallArgument("entity")


def find_redirect_targets(session: Session, sent: Sequence[EntityId]) -> dict[EntityId, KnownEntityId]:
    """Each sent id with the id that it redirects to, the lowest target first. An id that is not an entity fails."""
    targets = dict(
        session.execute(
            select(Entity.id, Entity.redirect_target_id).where(Entity.id.in_(sent)).order_by(Entity.redirect_target_id)
        ).all()
    )
    if unknown := [each for each in sent if each not in targets]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    return {each: KnownEntityId(target) for each, target in targets.items()}


def get_known_entities(entities: SentEntities = sent_entities, session: Session = SessionDep) -> list[KnownEntity]:
    """The redirect target of each sent id, in the same order."""
    targets = find_redirect_targets(session, entities)
    loaded = {
        entity.id: entity for entity in session.scalars(select(Entity).where(Entity.id.in_(list(targets.values()))))
    }
    return [
        KnownEntity(entity=loaded[targets[each]], redirected_from=None if targets[each] == each else each)
        for each in entities
    ]


def get_known_entity(entity_id: SentEntity = sent_entity, session: Session = SessionDep) -> Entity:
    """The redirect target of the sent id."""
    [known] = get_known_entities([entity_id], session)
    return known.entity


KnownEntitiesDep = Depends(get_known_entities)
KnownEntityDep = Depends(get_known_entity)
