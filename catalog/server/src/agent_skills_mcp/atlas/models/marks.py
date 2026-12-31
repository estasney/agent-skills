from typing import Annotated, Literal

from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.recognition.directives import Directive

Directives = Annotated[
    list[Directive],
    Field(
        min_length=1,
        description="Text Directives: `text=[prefix-,]start[,end][,-suffix]`. Each matches exactly one place.\n"
        "Percent-encode `%`, `-` and `,` in a term.\n"
        "A prefix or a suffix tells occurrences apart.\n"
        "Marked text has no white space at its ends. Put that in the prefix or the suffix.",
    ),
]


class CompleteMarks(ClosedModel):
    """All the marks of a range. `directives` is null when the range has no name."""

    range: ListedRangeId
    directives: Directives | None
    complete: Literal[True] = Field(description="true: the range has all its marks now. It takes no more.")


class PartialMarks(ClosedModel):
    """Some marks of a range. A later call brings more."""

    range: ListedRangeId
    directives: Directives
    complete: Literal[False] = Field(description="false: more marks come later.")


SentMarks = Annotated[CompleteMarks | PartialMarks, Field(discriminator="complete")]


class MarksStored(ClosedModel):
    marks_stored: int
