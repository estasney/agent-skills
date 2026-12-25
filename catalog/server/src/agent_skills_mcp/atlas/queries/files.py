import os
from pathlib import Path

from sqlalchemy import Select, select

from agent_skills_mcp.atlas.tables import File


def select_files_below(location: Path) -> Select[File]:
    """The files of the inventory below a folder."""
    return select(File).where(File.path.startswith(f"{location}{os.sep}", autoescape=True))
