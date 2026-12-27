import os
from pathlib import Path

from sqlalchemy import Select, select

from agent_skills_mcp.atlas.tables import File, Range


def select_files_below(location: Path) -> Select[File]:
    """The files of the inventory below a folder."""
    return select(File).where(File.path.startswith(f"{location}{os.sep}", autoescape=True))


def select_range_hashes_below(location: Path) -> Select[int, str]:
    """The id of each file below a folder with the hash of each content of it that has ranges."""
    below = File.path.startswith(f"{location}{os.sep}", autoescape=True)
    return select(Range.file_id, Range.hash).distinct().join(File).where(below)
