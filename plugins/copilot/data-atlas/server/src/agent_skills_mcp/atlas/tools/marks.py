from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.deps.marks import RangeMarksDep
from agent_skills_mcp.atlas.deps.ranges import RangeToMarkDep
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.models.marks import NamesMarked
from agent_skills_mcp.atlas.recognition.directives import Directive
from agent_skills_mcp.atlas.recognition.marks import Mark, mark_names
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Range


def mark_range(
    range: ListedRangeId,
    directives: Annotated[
        list[Directive],
        Field(
            min_length=1,
            description="Text Directives in the form `text=[prefix-,]start[,end][,-suffix]` "
            "that each match exactly one place in the range.\n"
            "Percent-encode the characters `%` `-` and `,` in each term.\n"
            "Other characters may stay as they are.\n"
            "Add a prefix or a suffix to tell occurrences apart.\n"
            "The marked text does not begin or end with white space.\n"
            "That white space goes in the prefix or the suffix.",
        ),
    ],
    known: Range = RangeToMarkDep,
    marks: list[Mark] = RangeMarksDep,
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> NamesMarked:
    """
    Mark each place where the text of a range at the mark stage has a name.
    Send all the Text Directives of the range in one call.
    All marks of one name in the range are one mention.
    The reply has one mention per name with its M id, its quotes and its candidate entities.
    The quotes of a mention are the exact texts of its marks.
    They are a set: each exact text is there one time.
    Their order means nothing.
    One directive that matches no place or more than one place fails the whole call, and the call marks nothing.
    The error names each such directive.
    Correct them and send all directives again.
    A mark that the range already has stays as it is.
    """
    marked = mark_names(session, settings, known, marks)
    session.commit()
    return marked
