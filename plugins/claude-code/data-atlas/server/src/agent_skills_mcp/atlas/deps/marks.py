from dataclasses import dataclass

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.ranges import get_known_range, get_range_to_mark
from agent_skills_mcp.atlas.models.marks import SentMarks
from agent_skills_mcp.atlas.recognition.marks import Mark, find_marks
from agent_skills_mcp.atlas.tables.ranges import Range

sent_marks = CallArgument("marks")


@dataclass(frozen=True)
class VerifiedMarks:
    """
    The marks of one call after the checks. The range takes marks, and each mark is at exactly one place of it.
    `marks` is None when the range has no name.
    """

    range: Range
    marks: list[Mark] | None
    complete: bool


def get_verified_marks(sent: SentMarks = sent_marks, session: Session = SessionDep) -> VerifiedMarks:
    known_range = get_range_to_mark(get_known_range(sent.range, session))
    match sent.directives:
        case None:
            return VerifiedMarks(range=known_range, marks=None, complete=sent.complete)
        case directives:
            range_text = session.scalars(select(Range.text).where(Range.id == known_range.id)).one()
            found = [(directive, find_marks(range_text, known_range.start, directive)) for directive in directives]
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
            marks = [mark for _, places in found for mark in places]
            return VerifiedMarks(range=known_range, marks=marks, complete=sent.complete)


VerifiedMarksDep = Depends(get_verified_marks)
