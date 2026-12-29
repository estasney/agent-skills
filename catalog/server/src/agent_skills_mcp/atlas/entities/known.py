from dataclasses import dataclass
from typing import assert_never

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.entities import FoundEntity, RedirectedEntity
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.entities import Entity


@dataclass(frozen=True)
class KnownEntity:
    """The redirect target of a sent id. `redirected_from` is None when the sent id is not a merged id."""

    entity: Entity
    redirected_from: EntityId | None


def describe_known_entity(known: KnownEntity) -> FoundEntity | RedirectedEntity:
    """The reply for one sent id."""
    found = FoundEntity.model_validate(known.entity, from_attributes=True)
    match known.redirected_from:
        case None:
            return found
        case str() as merged:
            return RedirectedEntity(redirected_from=merged, **dict(found))
        case _ as never:
            assert_never(never)


def read_found_entity(session: Session, entity_id: EntityId) -> FoundEntity:
    """The entity as the database has it now, with its aliases and its files, after the writes of the session."""
    entity = session.get_one(Entity, entity_id, populate_existing=True)
    return FoundEntity.model_validate(entity, from_attributes=True)
