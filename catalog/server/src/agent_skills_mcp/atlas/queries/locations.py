import os
from pathlib import Path

from sqlalchemy import ColumnElement, and_, or_

from agent_skills_mcp.atlas import orm


def build_location_condition(location: Path) -> ColumnElement[bool]:
    start = str(location).removesuffix(os.sep) + os.sep
    stop = start.removesuffix(os.sep) + chr(ord(os.sep) + 1)
    return or_(orm.File.path == str(location), and_(orm.File.path >= start, orm.File.path < stop))
