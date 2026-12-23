import unicodedata
from collections.abc import Generator
from urllib.parse import unquote_to_bytes

from agent_skills_mcp.atlas.records import Closed


class Directive(Closed):
    prefix: str | None
    start: str
    end: str | None
    suffix: str | None


class Position(Closed):
    start: int
    end: int


class BadDirective(ValueError):
    pass


class NoTextPrefix(BadDirective):
    pass


class TooManyTerms(BadDirective):
    pass


class NoStartTerm(BadDirective):
    pass


class TooManyMiddleTerms(BadDirective):
    pass


class EmptyTerm(BadDirective):
    pass


class UnencodedHyphen(BadDirective):
    def __init__(self, term: str) -> None:
        super().__init__(term)
        self.term = term


class UndecodableTerm(BadDirective):
    def __init__(self, term: str) -> None:
        super().__init__(term)
        self.term = term


class UnencodedCharacters(BadDirective):
    def __init__(self, characters: list[str]) -> None:
        super().__init__(characters)
        self.characters = characters


class Unmatched(ValueError):
    def __init__(self, places: int) -> None:
        super().__init__(places)
        self.places = places


class Blank(ValueError):
    pass


class Refused(ValueError):
    def __init__(self, failures: dict[str, BadDirective | Unmatched | Blank]) -> None:
        super().__init__(failures)
        self.failures = failures


def list_reserved_characters() -> frozenset[str]:
    return frozenset(' "<>`&')


def is_noncharacter(each: str) -> bool:
    return "\ufdd0" <= each <= "\ufdef" or ord(each) & 0xFFFE == 0xFFFE


def needs_encoding(each: str) -> bool:
    return each in list_reserved_characters() or unicodedata.category(each) in ("Cc", "Cs") or is_noncharacter(each)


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
        Position(start=start, end=stop)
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
        raise Blank
    match find_matches(text, wanted):
        case [one]:
            return one
        case []:
            raise Unmatched(0)
        case many:
            raise Unmatched(len(many))


def find_positions(text: str, sent: list[str]) -> list[Position]:
    failed: dict[str, BadDirective | Unmatched | Blank] = {}
    found: dict[Position, None] = {}
    for each in sent:
        try:
            found[find_position(text, each)] = None
        except (BadDirective, Unmatched, Blank) as why:
            failed[each] = why
    if failed:
        raise Refused(failed)
    return list(found)
