from typing import Annotated, Literal

from pydantic import Field

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import ListedRangeId
from agent_skills_mcp.atlas.recognition.directives import Directive

Directives = Annotated[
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
]


class CompleteMarks(ClosedModel):
    """All the marks of a range. `directives` is null when the range has no name."""

    range: ListedRangeId
    directives: Directives | None
    complete: Literal[True] = Field(
        description="true: the range has all its marks with this call. It then takes resolutions and no more marks."
    )


class PartialMarks(ClosedModel):
    """Some marks of a range. A later call brings more."""

    range: ListedRangeId
    directives: Directives
    complete: Literal[False] = Field(description="false: the marks are partial, and a later call brings more.")


SentMarks = Annotated[CompleteMarks | PartialMarks, Field(discriminator="complete")]


class MarksStored(ClosedModel):
    marks_stored: int
