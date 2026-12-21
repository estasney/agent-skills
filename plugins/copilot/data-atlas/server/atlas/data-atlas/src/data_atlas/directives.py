import unicodedata
from collections.abc import Generator
from urllib.parse import unquote_to_bytes

from data_atlas.store import Closed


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


class Unmatched(ValueError):
    pass


class Blank(ValueError):
    pass


class Refused(ValueError):
    def __init__(self, failures: dict[str, BadDirective | Unmatched | Blank]) -> None:
        self.failures = failures
        super().__init__("; ".join(f"{sent!r}: {why}" for sent, why in failures.items()))


def must_encode() -> frozenset[str]:
    return frozenset(' "<>`&')


def noncharacter(each: str) -> bool:
    return "\ufdd0" <= each <= "\ufdef" or ord(each) & 0xFFFE == 0xFFFE


def unsendable(each: str) -> bool:
    return each in must_encode() or unicodedata.category(each) in ("Cc", "Cs") or noncharacter(each)


def term(raw: str) -> str:
    if not raw:
        raise BadDirective("a term is empty")
    if "-" in raw:
        raise BadDirective(f"term {raw!r} has an unencoded '-'")
    try:
        return unquote_to_bytes(raw).decode("utf-8")
    except UnicodeDecodeError as wrong:
        raise BadDirective(f"term {raw!r} does not percent-decode to UTF-8") from wrong


def directive(sent: str) -> Directive:
    if not sent.startswith("text="):
        raise BadDirective("it does not start with 'text='")
    value = sent.removeprefix("text=")
    unencoded = sorted({each for each in value if unsendable(each)})
    if unencoded:
        raise BadDirective(f"these characters must be percent-encoded: {unencoded}")
    tokens = value.split(",")
    if len(tokens) > 4:
        raise BadDirective("it has more than four terms")
    prefix = suffix = None
    if tokens[0].endswith("-"):
        prefix = term(tokens.pop(0)[:-1])
    if not tokens:
        raise BadDirective("it has no start term")
    if tokens[-1].startswith("-"):
        suffix = term(tokens.pop()[1:])
    match tokens:
        case [start]:
            return Directive(prefix=prefix, start=term(start), end=None, suffix=suffix)
        case [start, end]:
            return Directive(prefix=prefix, start=term(start), end=term(end), suffix=suffix)
        case []:
            raise BadDirective("it has no start term")
        case _:
            raise BadDirective("it has more than two terms between prefix and suffix")


def occurrences(text: str, found: str) -> list[int]:
    at = text.find(found)
    seen: list[int] = []
    while at >= 0:
        seen.append(at)
        at = text.find(found, at + 1)
    return seen


def stops(text: str, end: str | None, at: int) -> Generator[int]:
    if end is None:
        yield at
        return
    while (after := text.find(end, at)) >= 0:
        at = after + len(end)
        yield at


def matches(text: str, wanted: Directive) -> list[Position]:
    return [
        Position(start=start, end=stop)
        for start in occurrences(text, wanted.start)
        if text.endswith(wanted.prefix or "", 0, start)
        for stop in [
            next(
                (
                    each
                    for each in stops(text, wanted.end, start + len(wanted.start))
                    if text.startswith(wanted.suffix or "", each)
                ),
                None,
            )
        ]
        if stop is not None
    ]


def edged(wanted: Directive) -> bool:
    return wanted.start[0].isspace() or (wanted.end or wanted.start)[-1].isspace()


def position(text: str, sent: str) -> Position:
    wanted = directive(sent)
    if edged(wanted):
        raise Blank(
            "its text begins or ends with white space; mark the name without it, and put the space in the prefix or suffix"
        )
    match matches(text, wanted):
        case [one]:
            return one
        case []:
            raise Unmatched("it matches no text")
        case many:
            raise Unmatched(f"it matches {len(many)} places")


def positions(text: str, sent: list[str]) -> list[Position]:
    failed: dict[str, BadDirective | Unmatched | Blank] = {}
    found: dict[Position, None] = {}
    for each in sent:
        try:
            found[position(text, each)] = None
        except (BadDirective, Unmatched, Blank) as why:
            failed[each] = why
    if failed:
        raise Refused(failed)
    return list(found)
