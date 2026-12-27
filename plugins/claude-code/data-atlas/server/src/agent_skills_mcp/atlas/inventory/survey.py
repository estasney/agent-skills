from collections.abc import Mapping
from pathlib import Path
from typing import assert_never

from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.inventory.files import FileContent, list_unignored_files, read_file_contents
from agent_skills_mcp.atlas.inventory.ranges import cut_text_into_ranges
from agent_skills_mcp.atlas.models.inventory import InventorySurvey
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.entities import File
from agent_skills_mcp.atlas.tables.ranges import Range


def survey_location(session: Session, settings: Settings, location: Path) -> InventorySurvey:
    """Bring the inventory in line with the files at a location."""
    read = read_file_contents(list_unignored_files(location))
    store_file_contents(session, settings, location, read.contents)
    return InventorySurvey(
        unopened=[path.relative_to(location).as_posix() for path in read.unopened],
    )


def store_file_contents(
    session: Session, settings: Settings, location: Path, contents: Mapping[Path, FileContent]
) -> None:
    """A file at the location with no content leaves the list. Each content that is new is cut into ranges."""
    here = File.is_inside(location)
    known = {Path(file.path): file for file in session.scalars(select(File).where(here))}
    contents_cut = select(Range.file_id, Range.hash).distinct().join(Range.file).where(here)
    cut = {(file_id, content_hash) for file_id, content_hash in session.execute(contents_cut)}
    for path in known.keys() - contents.keys():
        known[path].listed = False
    for path, content in contents.items():
        match known.get(path):
            case None:
                new = File(path=str(path), hash=content.hash, listed=True)
                session.add_all([new, *cut_text_into_ranges(new, content, settings.range_max)])
            case File(hash=content.hash) as file:
                file.listed = True
            case File() as file:
                if (file.id, content.hash) not in cut:
                    session.add_all(cut_text_into_ranges(file, content, settings.range_max))
                file.hash = content.hash
                file.listed = True
            case _ as never:
                assert_never(never)
