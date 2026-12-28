from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.entities import (
    AddAliasesChange,
    Change,
    DescribeChange,
    FoundEntity,
    LinkFilesChange,
    RelabelChange,
    UnlinkFilesChange,
)
from agent_skills_mcp.atlas.search.names import index_names
from agent_skills_mcp.atlas.tables.entities import Entity, FileLink
from agent_skills_mcp.atlas.tables.files import File


def change_entity(session: Session, edited: Entity, change: Change) -> FoundEntity:
    match change:
        case AddAliasesChange(aliases=aliases):
            for alias in aliases:
                edited.add_alias(alias)
        case RelabelChange(label=label):
            edited.relabel(label)
        case DescribeChange(description=description):
            edited.describe(description)
        case LinkFilesChange(files=paths):
            link_files(session, edited, paths)
        case UnlinkFilesChange(files=paths):
            unlink_files(edited, paths)
        case _ as never:
            assert_never(never)
    try:
        session.flush()
    except IntegrityError as two_alike:
        raise ValueError("Another entity has this label and this description") from two_alike
    index_names(session, [edited])
    return FoundEntity.model_validate(edited, from_attributes=True)


def link_files(session: Session, entity: Entity, paths: Sequence[str]) -> None:
    """Link each file to the entity. A file of another entity, or a path outside the inventory, stops the call."""
    found = {file.path: file for file in session.scalars(select(File).where(File.path.in_(paths)))}
    links = session.scalars(select(FileLink).where(FileLink.file_id.in_([file.id for file in found.values()])))
    owners = {link.file.path: link.entity_id for link in links}
    refused: list[str] = []
    for path in paths:
        match found.get(path), owners.get(path):
            case None, _:
                refused.append(f"{path} is not a file in the inventory")
            case File() as free, None:
                entity.file_links.append(FileLink(file=free))
            case File(), entity.id:
                pass
            case File(), owner:
                refused.append(f"{path} is linked to {owner}. Unlink it there first")
            case _ as never:
                assert_never(never)
    if refused:
        raise ValueError(". ".join(refused))


def unlink_files(entity: Entity, paths: Sequence[str]) -> None:
    """Unlink each file from the entity. A path that the entity does not have stops the call."""
    linked = {link.file.path: link for link in entity.file_links}
    if missing := [path for path in paths if path not in linked]:
        raise ValueError(f"{', '.join(missing)} is not linked to this entity")
    for path in paths:
        entity.file_links.remove(linked[path])
