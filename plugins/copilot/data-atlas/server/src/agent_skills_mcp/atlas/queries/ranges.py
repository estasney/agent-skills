from sqlalchemy import ColumnElement, and_

from agent_skills_mcp.atlas.tables import File, Range


def is_current() -> ColumnElement[bool]:
    """The range is part of the work: the last survey listed its file with the content that the range was cut from."""
    return Range.file.has(and_(File.hash == Range.hash, File.listed))
