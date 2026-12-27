import re
from dataclasses import dataclass
from functools import cached_property
from typing import Self
from urllib.parse import unquote

from pydantic import ConfigDict, Field, RootModel, model_validator


@dataclass(frozen=True)
class DirectiveTerms:
    """The terms of a Text Directive, percent-decoded. A term that the agent left out is None."""

    prefix: str | None
    start: str
    end: str | None
    suffix: str | None


@dataclass(frozen=True)
class TextPlace:
    start: int
    stop: int


class Directive(RootModel[str]):
    """
    A Text Directive in the form `text=[prefix-,]start[,end][,-suffix]`. `-` and `,` in a term are percent-encoded.
    """

    model_config = ConfigDict(frozen=True)

    root: str = Field(pattern=r"^text=([^,-]+-,)?[^,-]+(,[^,-]+)?(,-[^,-]+)?$")

    @cached_property
    def terms(self) -> DirectiveTerms:
        term = "[^,-]+"
        parsed = re.fullmatch(
            f"text=(?:(?P<prefix>{term})-,)?(?P<start>{term})(?:,(?P<end>{term}))?(?:,-(?P<suffix>{term}))?", self.root
        )
        if parsed is None:
            raise ValueError("It must have the form text=[prefix-,]start[,end][,-suffix]")
        sent = {
            name: unquote(encoded, errors="strict")
            for name, encoded in parsed.groupdict().items()
            if encoded is not None
        }
        return DirectiveTerms(
            prefix=sent.get("prefix"), start=sent["start"], end=sent.get("end"), suffix=sent.get("suffix")
        )

    @model_validator(mode="after")
    def refuse_outer_white_space(self) -> Self:
        if self.terms.start[0].isspace() or (self.terms.end or self.terms.start)[-1].isspace():
            raise ValueError(
                "The marked text begins or ends with white space. Put that space in the prefix or the suffix"
            )
        return self


def find_directive_places(text: str, directive: Directive) -> list[TextPlace]:
    """
    Each place where the directive matches the text. The prefix stands right before the start and the suffix right
    after the end. With an end term, the match runs from the start to the nearest end that the suffix follows.
    """
    terms = directive.terms
    after_prefix = "" if terms.prefix is None else f"(?<={re.escape(terms.prefix)})"
    through_end = "" if terms.end is None else f".*?{re.escape(terms.end)}"
    before_suffix = "" if terms.suffix is None else f"(?={re.escape(terms.suffix)})"
    pattern = f"{after_prefix}{re.escape(terms.start)}{through_end}{before_suffix}"
    return [TextPlace(start=found.start(), stop=found.end()) for found in re.finditer(pattern, text, re.DOTALL)]
