import re
from dataclasses import dataclass
from functools import cached_property
from typing import Self
from urllib.parse import unquote

from pydantic import ConfigDict, Field, RootModel, model_validator


@dataclass(frozen=True)
class Terms:
    """The terms of a text directive, percent-decoded. A term that the agent left out is empty."""

    prefix: str
    start: str
    end: str
    suffix: str


@dataclass(frozen=True)
class Place:
    start: int
    stop: int


class Directive(RootModel[str]):
    """A text directive in the form that the agent sent. `-` and `,` in a term are percent-encoded."""

    model_config = ConfigDict(frozen=True)

    root: str = Field(pattern=r"^text=([^,-]+-,)?[^,-]+(,[^,-]+)?(,-[^,-]+)?$")

    @cached_property
    def terms(self) -> Terms:
        term = "[^,-]+"
        parsed = re.fullmatch(
            f"text=(?:(?P<prefix>{term})-,)?(?P<start>{term})(?:,(?P<end>{term}))?(?:,-(?P<suffix>{term}))?", self.root
        )
        if parsed is None:
            raise ValueError("It must have the form text=[prefix-,]start[,end][,-suffix]")
        return Terms(**{name: unquote(encoded or "", errors="strict") for name, encoded in parsed.groupdict().items()})

    @model_validator(mode="after")
    def refuse_outer_white_space(self) -> Self:
        if self.terms.start[0].isspace() or (self.terms.end or self.terms.start)[-1].isspace():
            raise ValueError(
                "The marked text begins or ends with white space. Put that space in the prefix or the suffix"
            )
        return self


def find_places(text: str, terms: Terms) -> list[Place]:
    """
    Each place where the terms match the text. The prefix stands right before the start and the suffix right
    after the end. With an end term, the match runs from the start to the nearest end that the suffix follows.
    """
    through_end = f".*?{re.escape(terms.end)}" if terms.end else ""
    pattern = f"(?<={re.escape(terms.prefix)}){re.escape(terms.start)}{through_end}(?={re.escape(terms.suffix)})"
    return [Place(start=found.start(), stop=found.end()) for found in re.finditer(pattern, text, re.DOTALL)]
