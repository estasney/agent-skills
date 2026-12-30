from dataclasses import astuple, dataclass

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.entities import sent_entities
from agent_skills_mcp.atlas.models.new_entities import SentNewEntities
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.tables.entities import Entity


@dataclass(frozen=True)
class VerifiedNewEntity:
    """A new entity whose label and description no entity has."""

    label: str
    normalized_label: NormalizedName
    description: str
    normalized_description: NormalizedName


def get_verified_new_entities(
    new_entities: SentNewEntities = sent_entities, session: Session = SessionDep
) -> list[VerifiedNewEntity]:
    pairs = [astuple(entity.normalized_pair) for entity in new_entities]
    taken = session.execute(
        select(Entity.label, Entity.redirect_target_id)
        .where(tuple_(Entity.normalized_label, Entity.normalized_description).in_(pairs))
        .distinct()
    ).all()
    if taken:
        raise ToolError(". ".join(f"{entity} has the label {label} and this description" for label, entity in taken))
    return [
        VerifiedNewEntity(
            label=entity.label,
            normalized_label=entity.normalized_pair.label,
            description=entity.description,
            normalized_description=entity.normalized_pair.description,
        )
        for entity in new_entities
    ]


VerifiedNewEntitiesDep = Depends(get_verified_new_entities)
