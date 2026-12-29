from typing import Self

from pydantic import Field, model_validator

from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.recognition.directives import Directive


class SentMarks(ClosedModel):
    """The marks of one call for a range."""

    directives: list[Directive] | None = Field(
        min_length=1,
        description="Text Directives in the form `text=[prefix-,]start[,end][,-suffix]` "
        "that each match exactly one place in the range.\n"
        "Percent-encode the characters `%` `-` and `,` in each term.\n"
        "Other characters may stay as they are.\n"
        "Add a prefix or a suffix to tell occurrences apart.\n"
        "The marked text does not begin or end with white space.\n"
        "That white space goes in the prefix or the suffix.\n"
        "Send null when the range has no name. `complete` is then true.",
    )
    complete: bool = Field(
        description="true when the range has all its marks with this call.\n"
        "The range then takes resolutions and no more marks.\n"
        "false when the marks are partial and a later call brings more.",
    )

    @model_validator(mode="after")
    def refuse_partial_marks_of_no_name(self) -> Self:
        if self.directives is None and not self.complete:
            raise ValueError("`directives` is null, so the range has no name. Then `complete` must be true")
        return self


class MarksStored(ClosedModel):
    marks_stored: int
