from dataclasses import dataclass
from typing import Annotated

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.ranges import RangeToMarkDep
from agent_skills_mcp.atlas.recognition.directives import Directive
from agent_skills_mcp.atlas.recognition.marks import Mark, find_marks
from agent_skills_mcp.atlas.tables.ranges import Range

SentDirectives = Annotated[
    list[Directive] | None,
    Field(
        min_length=1,
        description="Text Directives in the form `text=[prefix-,]start[,end][,-suffix]` "
        "that each match exactly one place in the range.\n"
        "Percent-encode the characters `%` `-` and `,` in each term.\n"
        "Other characters may stay as they are.\n"
        "Add a prefix or a suffix to tell occurrences apart.\n"
        "The marked text does not begin or end with white space.\n"
        "That white space goes in the prefix or the suffix.\n"
        "Send null when the range has no name. `marks_complete` is then true.",
    ),
]
SentMarksComplete = Annotated[
    bool,
    Field(
        description="true when the range has all its marks with this call.\n"
        "The range then takes resolutions and no more marks.\n"
        "false when the marks are partial and a later call brings more.",
    ),
]
sent_directives = CallArgument("directives")
sent_marks_complete = CallArgument("marks_complete")


@dataclass(frozen=True)
class VerifiedMarks:
    """The marks of one call, each at exactly one place of the range. `complete`: the range has all its marks."""

    marks: list[Mark]
    complete: bool


def get_verified_marks(
    directives: SentDirectives = sent_directives,
    marks_complete: SentMarksComplete = sent_marks_complete,
    known_range: Range = RangeToMarkDep,
    session: Session = SessionDep,
) -> VerifiedMarks:
    match directives:
        case None if marks_complete:
            return VerifiedMarks(marks=[], complete=True)
        case None:
            raise ToolError("`directives` is null, so the range has no name. Then `marks_complete` must be true")
        case _:
            range_text = session.scalars(select(Range.text).where(Range.id == known_range.id)).one()
            found = [(directive, find_marks(range_text, known_range.start, directive)) for directive in directives]
            not_found = [
                f"{directive.root} is not found in the range. A directive must match exactly one place"
                for directive, marks in found
                if not marks
            ]
            ambiguous = [
                f"{directive.root} is ambiguous. Add a prefix or a suffix so that it matches one place"
                for directive, marks in found
                if len(marks) > 1
            ]
            if refused := not_found + ambiguous:
                raise ToolError("\n".join(refused))
            return VerifiedMarks(marks=[mark for _, marks in found for mark in marks], complete=marks_complete)


VerifiedMarksDep = Depends(get_verified_marks)
