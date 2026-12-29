from dataclasses import dataclass

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.ranges import RangeToMarkDep
from agent_skills_mcp.atlas.models.marks import SentMarks
from agent_skills_mcp.atlas.recognition.marks import Mark, find_marks
from agent_skills_mcp.atlas.tables.ranges import Range

sent_marks = CallArgument("marks")


@dataclass(frozen=True)
class VerifiedMarks:
    """The marks of one call, each at exactly one place of the range. `complete`: the range has all its marks."""

    marks: list[Mark]
    complete: bool


def parse_marks(
    marks: SentMarks = sent_marks,
    known_range: Range = RangeToMarkDep,
    session: Session = SessionDep,
) -> VerifiedMarks:
    """The mark of each directive. Each directive matches exactly one place of the range."""
    range_text = session.scalars(select(Range.text).where(Range.id == known_range.id)).one()
    found = [(directive, find_marks(range_text, known_range.start, directive)) for directive in marks.directives or []]
    not_found = [
        f"{directive.root} is not found in the range. A directive must match exactly one place"
        for directive, places in found
        if not places
    ]
    ambiguous = [
        f"{directive.root} is ambiguous. Add a prefix or a suffix so that it matches one place"
        for directive, places in found
        if len(places) > 1
    ]
    if not_found or ambiguous:
        raise ToolError("\n".join(not_found + ambiguous))
    return VerifiedMarks(marks=[mark for _, places in found for mark in places], complete=marks.complete)


RangeMarksDep = Depends(parse_marks)
