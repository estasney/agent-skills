from dataclasses import dataclass
from typing import assert_never

from agent_skills_mcp.atlas.models.entities import FoundEntity, RedirectedEntity
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.entities import Entity


@dataclass(frozen=True)
class KnownEntity:
    """`redirected_from` is None when the sent id is not merged."""

    entity: Entity
    redirected_from: EntityId | None


def describe_known_entity(known: KnownEntity) -> FoundEntity | RedirectedEntity:
    found = FoundEntity.model_validate(known.entity, from_attributes=True)
    match known.redirected_from:
        case None:
            return found
        case str() as merged:
            return RedirectedEntity(redirected_from=merged, **dict(found))
        case _ as never:
            assert_never(never)
