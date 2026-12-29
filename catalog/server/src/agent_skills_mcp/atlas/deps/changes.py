from collections.abc import Sequence
from typing import NewType, assert_never

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.entities import KnownEntityDep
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
    DescribeChange,
    LinkFilesChange,
    RelabelChange,
    SentChange,
    UnlinkFilesChange,
)
from agent_skills_mcp.atlas.names import NormalizedPair, normalize_name
from agent_skills_mcp.atlas.tables.entities import Entity, FileLink
from agent_skills_mcp.atlas.tables.files import File

sent_change = CallArgument("change")

UnusedPair = NewType("UnusedPair", NormalizedPair)
"""A normalized label and description that no other entity has together."""


def get_unused_pair(session: Session, known_entity: Entity, pair: NormalizedPair) -> UnusedPair:
    other = session.scalars(
        select(Entity.redirect_target_id).where(
            Entity.key == pair.label, Entity.description_key == pair.description, Entity.id != known_entity.id
        )
    ).first()
    if other is not None:
        raise ToolError(f"{other} has this label and this description")
    return UnusedPair(pair)


def find_files_to_link(session: Session, known_entity: Entity, paths: Sequence[str]) -> list[int]:
    """The id of each file that no entity has. A file that this entity has needs no link."""
    found = session.execute(
        select(File.path, File.id, FileLink.entity_id)
        .outerjoin(FileLink, FileLink.file_id == File.id)
        .where(File.path.in_(paths))
    ).all()
    in_inventory = {path for path, _, _ in found}
    not_files = [f"{path} is not a file in the inventory" for path in paths if path not in in_inventory]
    taken = [
        f"{path} is linked to {owner}. Unlink it there first"
        for path, _, owner in found
        if owner not in {None, known_entity.id}
    ]
    if refused := not_files + taken:
        raise ToolError(". ".join(refused))
    return [file_id for _, file_id, owner in found if owner is None]


def find_files_to_unlink(session: Session, known_entity: Entity, paths: Sequence[str]) -> list[int]:
    """The id of each file, when this entity has each of them."""
    linked = session.execute(
        select(File.path, File.id)
        .join(FileLink, FileLink.file_id == File.id)
        .where(FileLink.entity_id == known_entity.id, File.path.in_(paths))
    ).all()
    linked_paths = {path for path, _ in linked}
    if missing := [path for path in paths if path not in linked_paths]:
        raise ToolError(f"{', '.join(missing)} is not linked to this entity")
    return [file_id for _, file_id in linked]


def get_verified_change(
    change: SentChange = sent_change, known_entity: Entity = KnownEntityDep, session: Session = SessionDep
) -> VerifiedChange:
    """The change, with what the database must have for it."""
    match change:
        case RelabelChange(label=label):
            wanted = NormalizedPair(label=normalize_name(label), description=known_entity.description_key)
            return Relabel(label=label, key=get_unused_pair(session, known_entity, wanted).label)
        case DescribeChange(description=description):
            wanted = NormalizedPair(label=known_entity.key, description=normalize_name(description))
            return Describe(
                description=description,
                description_key=get_unused_pair(session, known_entity, wanted).description,
            )
        case AddAliasesChange(aliases=aliases):
            return AddAliases(
                aliases=[
                    NewAlias(text=alias, key=normalize_name(alias)) for alias in aliases if alias != known_entity.label
                ]
            )
        case LinkFilesChange(files=paths):
            return LinkFiles(file_ids=find_files_to_link(session, known_entity, paths))
        case UnlinkFilesChange(files=paths):
            return UnlinkFiles(file_ids=find_files_to_unlink(session, known_entity, paths))
        case _ as never:
            assert_never(never)


VerifiedChangeDep = Depends(get_verified_change)
