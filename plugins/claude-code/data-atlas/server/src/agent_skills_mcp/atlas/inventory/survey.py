from collections.abc import Mapping
from pathlib import Path
from typing import assert_never

from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.inventory.cut import cut_text_into_ranges
from agent_skills_mcp.atlas.inventory.files import FileContent, list_unignored_files, read_file_contents
from agent_skills_mcp.atlas.models.inventory import InventorySurvey
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.files import Content, File


def survey_location(session: Session, settings: Settings, location: Path) -> InventorySurvey:
    """Make the inventory match the files at a location."""
    read = read_file_contents(list_unignored_files(location))
    store_file_contents(session, settings, location, read.contents)
    return InventorySurvey(
        unopened=[path.relative_to(location).as_posix() for path in read.unopened],
    )


def store_file_contents(
    session: Session, settings: Settings, location: Path, contents: Mapping[Path, FileContent]
) -> None:
    """Record in the inventory what each file at a location holds now."""
    here = File.is_inside(location)
    known = {Path(file.path): file for file in session.scalars(select(File).where(here))}
    contents_stored = select(Content.file_id, Content.hash).join(Content.file).where(here)
    stored = {(file_id, content_hash) for file_id, content_hash in session.execute(contents_stored)}
    for path in known.keys() - contents.keys():
        known[path].listed = False
    for path, found in contents.items():
        match known.get(path):
            case None:
                file = File(path=str(path), hash=found.hash, listed=True)
                session.add(file)
            case File() as file:
                file.hash = found.hash
                file.listed = True
            case _ as never:
                assert_never(never)
        if found.text is not None and (file.id, found.hash) not in stored:
            content = Content(file=file, hash=found.hash, text=found.text)
            session.add_all([content, *cut_text_into_ranges(content, settings.range_max)])
