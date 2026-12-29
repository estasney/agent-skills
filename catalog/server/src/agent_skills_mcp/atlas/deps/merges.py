from dataclasses import dataclass
from itertools import groupby

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.entities import sent_entities
from agent_skills_mcp.atlas.models.entities import SentEntitiesToMerge
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.entities import Entity


@dataclass(frozen=True)
class EntitiesToMerge:
    """Different entities. `kept` has the lowest id."""

    kept: EntityId
    merged: list[EntityId]


def get_entities_to_merge(
    entities: SentEntitiesToMerge = sent_entities, session: Session = SessionDep
) -> EntitiesToMerge:
    """The redirect targets of the sent ids, each one time, the lowest id first."""
    found = session.execute(
        select(Entity.id, Entity.redirect_target_id).where(Entity.id.in_(entities)).order_by(Entity.redirect_target_id)
    ).all()
    known = {entity for entity, _ in found}
    if unknown := [each for each in entities if each not in known]:
        raise ToolError(f"{', '.join(unknown)} is not an entity")
    match [target for target, _ in groupby(target for _, target in found)]:
        case [kept, *merged] if merged:
            return EntitiesToMerge(kept=kept, merged=merged)
        case _:
            raise ToolError(f"{', '.join(entities)} is one entity. A merge takes different entities")


EntitiesToMergeDep = Depends(get_entities_to_merge)
