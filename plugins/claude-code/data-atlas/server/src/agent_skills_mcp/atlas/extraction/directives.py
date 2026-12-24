import unicodedata
from collections.abc import Generator, Sequence
from dataclasses import dataclass
from urllib.parse import unquote_to_bytes

from agent_skills_mcp.atlas.errors.base import ListRefused
from agent_skills_mcp.atlas.errors.extraction import (
    DirectiveRefused,
    EdgeSpace,
    EmptyTerm,
    MatchedTwice,
    NoStartTerm,
    NoTextPrefix,
    TooManyMiddleTerms,
    TooManyTerms,
    UndecodableTerm,
    UnencodedCharacters,
    UnencodedHyphen,
    Unmatched,
)


@dataclass(frozen=True)
class Directive:
    prefix: str | None
    start: str
    end: str | None
    suffix: str | None


@dataclass(frozen=True)
class Position:
    start: int
    stop: int


def is_noncharacter(each: str) -> bool:
    return "\ufdd0" <= each <= "\ufdef" or ord(each) & 0xFFFE == 0xFFFE


def needs_encoding(each: str) -> bool:
    return each in ' "<>`&' or unicodedata.category(each) in ("Cc", "Cs") or is_noncharacter(each)


def decode_term(raw: str) -> str:
    if not raw:
        raise EmptyTerm
    if "-" in raw:
        raise UnencodedHyphen(raw)
    try:
        return unquote_to_bytes(raw).decode("utf-8")
    except UnicodeDecodeError as wrong:
        raise UndecodableTerm(raw) from wrong


def parse_directive(sent: str) -> Directive:
    if not sent.startswith("text="):
        raise NoTextPrefix
    value = sent.removeprefix("text=")
    unencoded = sorted({each for each in value if needs_encoding(each)})
    if unencoded:
        raise UnencodedCharacters(unencoded)
    tokens = value.split(",")
    if len(tokens) > 4:
        raise TooManyTerms
    prefix = suffix = None
    if tokens[0].endswith("-"):
        prefix = decode_term(tokens.pop(0)[:-1])
    if not tokens:
        raise NoStartTerm
    if tokens[-1].startswith("-"):
        suffix = decode_term(tokens.pop()[1:])
    match tokens:
        case [start]:
            return Directive(prefix=prefix, start=decode_term(start), end=None, suffix=suffix)
        case [start, end]:
            return Directive(prefix=prefix, start=decode_term(start), end=decode_term(end), suffix=suffix)
        case []:
            raise NoStartTerm
        case _:
            raise TooManyMiddleTerms


def find_occurrences(text: str, found: str) -> list[int]:
    at = text.find(found)
    seen: list[int] = []
    while at >= 0:
        seen.append(at)
        at = text.find(found, at + 1)
    return seen


def find_ends(text: str, end: str | None, at: int) -> Generator[int]:
    if end is None:
        yield at
        return
    while (after := text.find(end, at)) >= 0:
        at = after + len(end)
        yield at


def find_matches(text: str, wanted: Directive) -> list[Position]:
    return [
        Position(start=start, stop=stop)
        for start in find_occurrences(text, wanted.start)
        if wanted.prefix is None or text.endswith(wanted.prefix, 0, start)
        for stop in [
            next(
                (
                    each
                    for each in find_ends(text, wanted.end, start + len(wanted.start))
                    if wanted.suffix is None or text.startswith(wanted.suffix, each)
                ),
                None,
            )
        ]
        if stop is not None
    ]


def has_edge_space(wanted: Directive) -> bool:
    return wanted.start[0].isspace() or (wanted.end or wanted.start)[-1].isspace()


def find_position(text: str, sent: str) -> Position:
    wanted = parse_directive(sent)
    if has_edge_space(wanted):
        raise EdgeSpace
    match find_matches(text, wanted):
        case [one]:
            return one
        case []:
            raise Unmatched
        case many:
            raise MatchedTwice(len(many))


def find_positions(text: str, sent: Sequence[str]) -> list[Position]:
    refusals: dict[int, DirectiveRefused] = {}
    found: dict[Position, None] = {}
    for index, each in enumerate(sent):
        try:
            found[find_position(text, each)] = None
        except DirectiveRefused as why:
            refusals[index] = why
    if refusals:
        raise ListRefused(refusals)
    return list(found)
