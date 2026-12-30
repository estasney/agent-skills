from dataclasses import dataclass
from itertools import groupby

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.entities import find_redirect_targets, sent_entities
from agent_skills_mcp.atlas.entities.known import KnownEntityId
from agent_skills_mcp.atlas.models.entities import SentEntitiesToMerge


@dataclass(frozen=True)
class EntitiesToMerge:
    """`kept_entity` has the lowest id."""

    kept_entity: KnownEntityId
    merged_entities: list[KnownEntityId]


def get_entities_to_merge(
    entities: SentEntitiesToMerge = sent_entities, session: Session = SessionDep
) -> EntitiesToMerge:
    targets = find_redirect_targets(session, entities)
    match [target for target, _ in groupby(targets.values())]:
        case [kept, *merged] if merged:
            return EntitiesToMerge(kept_entity=kept, merged_entities=merged)
        case _:
            raise ToolError(f"{', '.join(entities)} is one entity. A merge takes different entities")


EntitiesToMergeDep = Depends(get_entities_to_merge)
