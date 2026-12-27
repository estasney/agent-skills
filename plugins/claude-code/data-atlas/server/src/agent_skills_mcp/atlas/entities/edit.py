from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.entities import (
    AliasChange,
    Change,
    DescribeChange,
    FoundEntity,
    LinkFilesChange,
    RelabelChange,
    UnlinkFilesChange,
)
from agent_skills_mcp.atlas.search.names import index_names
from agent_skills_mcp.atlas.tables.entities import Entity, File


def change_entity(session: Session, edited: Entity, change: Change) -> FoundEntity:
    match change:
        case AliasChange(aliases=aliases):
            for alias in aliases:
                edited.add_alias(alias)
        case RelabelChange(label=label):
            edited.relabel(label)
        case DescribeChange(description=description):
            edited.description = description
        case LinkFilesChange(files=paths):
            link_files(session, edited, paths)
        case UnlinkFilesChange(unlink_files=paths):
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
    refused: list[str] = []
    for path in paths:
        match found.get(path):
            case None:
                refused.append(f"{path} is not a file in the inventory")
            case File(entity_id=None | entity.id) as free:
                free.entity = entity
            case File(entity_id=owner):
                refused.append(f"{path} is linked to {owner}. Unlink it there first")
            case _ as never:
                assert_never(never)
    if refused:
        raise ValueError(". ".join(refused))


def unlink_files(entity: Entity, paths: Sequence[str]) -> None:
    """Unlink each file from the entity. A path that the entity does not have stops the call."""
    linked = {file.path: file for file in entity.files}
    if missing := [path for path in paths if path not in linked]:
        raise ValueError(f"{', '.join(missing)} is not linked to this entity")
    for path in paths:
        entity.files.remove(linked[path])
