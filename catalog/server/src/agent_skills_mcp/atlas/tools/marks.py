from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.deps.ranges import RangeToMarkDep
from agent_skills_mcp.atlas.extraction.directives import Directive
from agent_skills_mcp.atlas.extraction.marks import mark_names
from agent_skills_mcp.atlas.models.extraction import NamesMarked
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Range


def mark(
    range: ListedRangeId,
    directives: Annotated[
        list[Directive],
        Field(
            min_length=1,
            description="text directives in the form `text=[prefix-,]start[,end][,-suffix]` "
            "that each match exactly one place in the range.\n"
            "Percent-encode the characters `%` `-` and `,` in each term.\n"
            "Other characters may stay as they are.\n"
            "Add a prefix or a suffix to tell occurrences apart.\n"
            "The marked text does not begin or end with white space.\n"
            "That white space goes in the prefix or the suffix.",
        ),
    ],
    known: Range = RangeToMarkDep,
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> NamesMarked:
    """
    Mark names in the text of a range at the mark stage.
    The reply has one M item per name with its quotes and its candidate entities.
    It names in `unmatched` each directive that matches no place or more than one place, and marks the others.
    Call it again to mark more names.
    A mark that the range already has stays as it is.
    """
    marked = mark_names(session, settings, known, directives)
    session.commit()
    return marked
