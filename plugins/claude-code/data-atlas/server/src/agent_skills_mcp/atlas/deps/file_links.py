from collections.abc import Sequence

from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.tables.entities import Entity, FileLink
from agent_skills_mcp.atlas.tables.files import File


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
