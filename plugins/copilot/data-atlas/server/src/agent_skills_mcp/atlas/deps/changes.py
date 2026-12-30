from typing import NewType, assert_never

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.entities import KnownEntityDep
from agent_skills_mcp.atlas.deps.file_links import find_files_to_link, find_files_to_unlink
from agent_skills_mcp.atlas.entities.edit import (
    NewAlias,
    NewAliases,
    NewDescription,
    NewFileLinks,
    NewLabel,
    RemovedFileLinks,
    VerifiedChange,
)
from agent_skills_mcp.atlas.models.changes import (
    DescriptionChange,
    LabelChange,
    NewAliasesChange,
    NewFileLinksChange,
    RemovedFileLinksChange,
    SentChange,
)
from agent_skills_mcp.atlas.names import NormalizedLabelAndDescription, normalize_name
from agent_skills_mcp.atlas.tables.entities import Entity

sent_change = CallArgument("change")

UniqueLabelAndDescription = NewType("UniqueLabelAndDescription", NormalizedLabelAndDescription)
"""A normalized label and description that no other entity has together."""


def get_unique_label_and_description(
    session: Session, known_entity: Entity, pair: NormalizedLabelAndDescription
) -> UniqueLabelAndDescription:
    """An id that redirects to this entity is this entity."""
    other = session.scalars(
        select(Entity.redirect_target_id).where(
            Entity.normalized_label == pair.label,
            Entity.normalized_description == pair.description,
            Entity.redirect_target_id != known_entity.id,
        )
    ).first()
    if other is not None:
        raise ToolError(f"{other} has this label and this description")
    return UniqueLabelAndDescription(pair)


def get_verified_change(
    change: SentChange = sent_change, known_entity: Entity = KnownEntityDep, session: Session = SessionDep
) -> VerifiedChange:
    match change:
        case LabelChange(label=label):
            wanted = NormalizedLabelAndDescription(
                label=normalize_name(label), description=known_entity.normalized_description
            )
            return NewLabel(
                label=label, normalized_label=get_unique_label_and_description(session, known_entity, wanted).label
            )
        case DescriptionChange(description=description):
            wanted = NormalizedLabelAndDescription(
                label=known_entity.normalized_label, description=normalize_name(description)
            )
            return NewDescription(
                description=description,
                normalized_description=get_unique_label_and_description(session, known_entity, wanted).description,
            )
        case NewAliasesChange(aliases=aliases):
            return NewAliases(
                aliases=[NewAlias(text=alias, normalized_text=normalize_name(alias)) for alias in aliases]
            )
        case NewFileLinksChange(files=paths):
            return NewFileLinks(file_ids=find_files_to_link(session, known_entity, paths))
        case RemovedFileLinksChange(files=paths):
            return RemovedFileLinks(file_ids=find_files_to_unlink(session, known_entity, paths))
        case _ as never:
            assert_never(never)


VerifiedChangeDep = Depends(get_verified_change)
