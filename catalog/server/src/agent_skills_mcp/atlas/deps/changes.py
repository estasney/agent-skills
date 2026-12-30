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
    AddAliases,
    Describe,
    LinkFiles,
    NewAlias,
    Relabel,
    UnlinkFiles,
    VerifiedChange,
)
from agent_skills_mcp.atlas.models.changes import (
    AddAliasesChange,
    DescriptionChange,
    LabelChange,
    LinkFilesChange,
    SentChange,
    UnlinkFilesChange,
)
from agent_skills_mcp.atlas.names import NormalizedPair, normalize_name
from agent_skills_mcp.atlas.tables.entities import Entity

sent_change = CallArgument("change")

UniqueLabelAndDescription = NewType("UniqueLabelAndDescription", NormalizedPair)
"""A normalized label and description that no other entity has together."""


def get_unique_label_and_description(
    session: Session, known_entity: Entity, pair: NormalizedPair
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
            wanted = NormalizedPair(label=normalize_name(label), description=known_entity.normalized_description)
            return Relabel(
                label=label, normalized_label=get_unique_label_and_description(session, known_entity, wanted).label
            )
        case DescriptionChange(description=description):
            wanted = NormalizedPair(label=known_entity.normalized_label, description=normalize_name(description))
            return Describe(
                description=description,
                normalized_description=get_unique_label_and_description(session, known_entity, wanted).description,
            )
        case AddAliasesChange(aliases=aliases):
            return AddAliases(
                aliases=[NewAlias(text=alias, normalized_text=normalize_name(alias)) for alias in aliases]
            )
        case LinkFilesChange(files=paths):
            return LinkFiles(file_ids=find_files_to_link(session, known_entity, paths))
        case UnlinkFilesChange(files=paths):
            return UnlinkFiles(file_ids=find_files_to_unlink(session, known_entity, paths))
        case _ as never:
            assert_never(never)


VerifiedChangeDep = Depends(get_verified_change)
