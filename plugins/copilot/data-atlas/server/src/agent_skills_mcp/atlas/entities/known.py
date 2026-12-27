from dataclasses import dataclass
from typing import assert_never

from agent_skills_mcp.atlas.models.entities import FoundEntity, RedirectedEntity
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.entities import Entity


@dataclass(frozen=True)
class KnownEntity:
    """
    The entity that a sent id leads to after merges.
    `redirected_from` is the sent id when it is a merged id. It is None when the sent id is the id of the entity.
    """

    entity: Entity
    redirected_from: EntityId | None


def describe_known_entity(known: KnownEntity) -> FoundEntity | RedirectedEntity:
    """The reply for one sent id. Only an entity that a merged id leads to names the id it was redirected from."""
    found = FoundEntity.model_validate(known.entity, from_attributes=True)
    match known.redirected_from:
        case None:
            return found
        case str() as merged:
            return RedirectedEntity(
                id=found.id,
                redirected_from=merged,
                label=found.label,
                description=found.description,
                aliases=found.aliases,
                files=found.files,
            )
        case _ as never:
            assert_never(never)
