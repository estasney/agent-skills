import re
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import unquote

from pydantic import PlainValidator


@dataclass(frozen=True)
class Directive:
    """A text directive, parsed. A term that the agent left out is empty."""

    sent: str
    prefix: str
    start: str
    end: str
    suffix: str


@dataclass(frozen=True)
class Place:
    start: int
    stop: int


def parse_directive(sent: str) -> Directive:
    term = "[^,-]+"
    parsed = re.fullmatch(
        f"text=(?:(?P<prefix>{term})-,)?(?P<start>{term})(?:,(?P<end>{term}))?(?:,-(?P<suffix>{term}))?", sent
    )
    if parsed is None:
        raise ValueError("It must have the form text=[prefix-,]start[,end][,-suffix] with `-` and `,` percent-encoded")
    terms = {name: unquote(encoded or "", errors="strict") for name, encoded in parsed.groupdict().items()}
    directive = Directive(sent=sent, **terms)
    if directive.start[0].isspace() or (directive.end or directive.start)[-1].isspace():
        raise ValueError("The marked text begins or ends with white space. Put that space in the prefix or the suffix")
    return directive


ParsedDirective = Annotated[Directive, PlainValidator(parse_directive, json_schema_input_type=str)]


def find_places(text: str, directive: Directive) -> list[Place]:
    """
    Each place where the directive matches the text. The prefix stands right before the start and the suffix right
    after the end. With an end term, the match runs from the start to the nearest end that the suffix follows.
    """
    through_end = f".*?{re.escape(directive.end)}" if directive.end else ""
    pattern = (
        f"(?<={re.escape(directive.prefix)}){re.escape(directive.start)}{through_end}(?={re.escape(directive.suffix)})"
    )
    return [Place(start=found.start(), stop=found.end()) for found in re.finditer(pattern, text, re.DOTALL)]
