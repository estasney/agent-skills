"""
The transcript parser: it puts the text in NFC with a line feed after each line, and finds the speaker label of each
line and the turns that the labels start. The store keeps the text with its labels. It is pure: the same text gives
the same stored text and the same turns.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from agent_skills_mcp.atlas.units import numbered_lines


def label_grammar() -> str:
    """
    A label that the user need not list: a letter or a digit, then at most 59 letters, digits, spaces, `_`, `.`,
    `,`, `'`, `&`, `/` or `-`.
    """
    return r"[^\W_][\w.,'&/ -]{0,59}?"


def labelled_line(label: str) -> re.Pattern[str]:
    """
    The start of a line that names its speaker: optional blanks and quote markers `>`; an optional time, in square
    brackets or followed by a blank; an optional `**`; the label, of the grammar given, optionally in square
    brackets; an optional note in parentheses; the closing `**` before or after the colon when it opened; and a
    colon that a blank or the end of the line follows.
    """
    time = r"\[[0-9:.,]+\][ \t]*|\d{1,2}(?::\d{2}){1,2}(?:[.,]\d+)?[ \t]+"
    return re.compile(
        rf"(?P<lead>[ \t]*(?:>[ \t]*)*(?:{time})?)(?P<open>\*\*)?(?P<bracket>\[)?(?P<label>{label})(?(bracket)\])"
        r"(?P<note>[ \t]*\([^()\n]{0,60}\))?(?(open)(?P<mid>\*\*)?)[ \t]*:(?(open)(?(mid)|\*\*))(?=[ \t]|$)"
    )


def listed_label(line: str, pattern: re.Pattern[str], listed: AbstractSet[str]) -> str | None:
    """
    The longest label at the start of the line whose label key the user listed, as the line spells it. `pattern`
    is `labelled_line` for a label of any characters. A note in parentheses may be part of a listed label.
    """
    ends = [
        end
        for end in range(len(line), 0, -1)
        if line[:end].endswith((":", ":**")) and line[end : end + 1] in {"", " ", "\t"}
    ]
    for end in ends:
        found = pattern.fullmatch(line, 0, end)
        if found is None:
            continue
        for spelled in (found["label"], found["label"] + (found["note"] or "")):
            if label_key(spelled) in listed:
                return spelled.strip()
    return None


def word_limit() -> int:
    """A matched label of more words is a label only when the user listed it."""
    return 6


def label_key(label: str) -> str:
    """Labels that differ only in letter case, blanks or Unicode composition name one speaker."""
    return unicodedata.normalize("NFC", " ".join(unicodedata.normalize("NFC", label).split()).casefold())


@dataclass(frozen=True)
class Turn:
    """The lines from a labelled line to the line before the next labelled line, with the key of its label."""

    first_line: int
    last_line: int
    label: str


@dataclass(frozen=True)
class Attendee:
    """
    One item of a header, as the transcript spells it, with its role in parentheses or after a dash. `entry` is the
    item as written, `line` the line that holds it. `speaker` is the label key of the speaker that it names.
    """

    line: int
    entry: str
    name: str
    role: str | None
    speaker: str | None


@dataclass(frozen=True)
class ParsedTranscript:
    """
    The text to store, its turns, each label key with the label as its first line spells it, in that order, and
    the items of its header.
    """

    text: str
    turns: tuple[Turn, ...]
    labels: Mapping[str, str]
    attendees: tuple[Attendee, ...]


@dataclass(frozen=True)
class Entry:
    """One item of a list: the line that holds it, the item as written, its name and its optional role."""

    line: int
    entry: str
    name: str
    role: str | None


def list_entry(line: int, item: str) -> Entry | None:
    """
    An item that is a name of the label grammar, at most six words, with an optional role in parentheses or after
    ` - `, an en dash or an em dash. None when the item is not such a name.
    """
    found = re.fullmatch(
        rf"(?P<name>{label_grammar()})(?:[ \t]*\((?P<paren>[^()\n]{{1,60}})\)|(?:[ \t]+-|[ \t]*[\u2013\u2014])[ \t]+"
        r"(?P<dash>[^\n]{1,60}))?",
        item,
    )
    if found is None or len(found["name"].split()) > word_limit():
        return None
    role = found["paren"] or found["dash"]
    return Entry(line, item, found["name"].strip(), None if role is None else role.strip())


def listed_entries(items: Sequence[tuple[int, str]]) -> tuple[Entry, ...] | None:
    """The entries of a list of at least two items, each a name. None when the items are not such a list."""
    entries = [list_entry(line, item.strip()) for line, item in items if item.strip()]
    named = tuple(entry for entry in entries if entry is not None)
    return named if len(named) >= 2 and len(named) == len(entries) else None


def line_items(text: str) -> list[str]:
    """
    The items of a list on one line: apart by `,` or `;`, and the last item also after `and` or `&` between blanks,
    with or without a comma before it.
    """
    *head, last = (item.strip() for item in re.split(r"[,;](?![^()]*\))", text))
    joined = re.fullmatch(r"(?:(?:and|&)[ \t]+)?(?P<before>.*\S)[ \t]+(?:and|&)[ \t]+(?P<after>\S.*)", last)
    tail = [last] if joined is None else [joined["before"], joined["after"]]
    if head and joined is None:
        tail = [re.sub(r"^(?:and|&)[ \t]+", "", last)]
    return [*head, *tail]


def names_speaker(name: str, spoken: AbstractSet[str]) -> str | None:
    """
    The label key of the speaker that a name names: the label is the full name, its first word, its last word or
    its initials. A title that ends with `.` before the name, such as `Dr.`, is left out of the match.
    """
    words = label_key(name).split()
    core = words[1:] if len(words) > 1 and words[0].endswith(".") else words
    whole = (" ".join(words), " ".join(core), core[0], core[-1])
    initials = "".join(word[0] for word in core) if len(core) > 1 else None
    return next(
        (
            key
            for key in sorted(spoken)
            if key in whole or (initials is not None and re.sub(r"[.\s]", "", key) == initials)
        ),
        None,
    )


def parse_transcript(text: str, listed: AbstractSet[str]) -> ParsedTranscript:
    """
    The text in NFC with a line feed after each line, and its turns. A labelled line starts a turn; the lines after
    it without a label belong to it. Lines before the first label belong to no turn. `listed`: the label keys that
    the user listed, which are labels at any length and of any characters, and are matched before the grammar.

    A header is a labelled line of a label that the user did not list, that labels no other line, and that comes
    before the first turn of every other label. Its text, or when it has none the lines after it up to a blank line
    or a labelled line, is a list of at least two items, apart by `,` or `;` or one on each line with an optional
    bullet mark; `and` or `&` before the last item of a line also separates it. Each item is a name with an optional role, and more than half of them name a speaker. A header
    starts no turn and its label names no speaker. Each item of it is an attendee. Any other line stays a turn.
    """
    general = labelled_line(label_grammar())
    any_label = labelled_line(".+?")
    lines = numbered_lines(unicodedata.normalize("NFC", text))
    labelled: list[tuple[int, str, str, str | None]] = []
    for number, line in enumerate(lines, start=1):
        spelled = listed_label(line, any_label, listed) if listed else None
        if spelled is not None:
            labelled.append((number, label_key(spelled), spelled, None))
            continue
        found = general.match(line)
        if found is None or len(found["label"].split()) > word_limit():
            continue
        labelled.append((number, label_key(found["label"]), found["label"].strip(), line[found.end() :]))
    numbers = [number for number, _, _, _ in labelled]
    first_of: dict[str, int] = {}
    count: dict[str, int] = {}
    for number, key, _, _ in labelled:
        first_of.setdefault(key, number)
        count[key] = count.get(key, 0) + 1

    def items_after(number: int) -> list[tuple[int, str]]:
        """The lines after a labelled line up to a blank line or a labelled line, without bullet marks."""
        items: list[tuple[int, str]] = []
        for later in range(number + 1, len(lines) + 1):
            if later in numbers or not lines[later - 1].strip():
                break
            items.append((later, re.sub(r"^[ \t]*(?:[-*\u2022]|\d+[.)])[ \t]+", "", lines[later - 1])))
        return items

    def header_entries(number: int, key: str, rest: str | None) -> tuple[Entry, ...] | None:
        if rest is None or count[key] != 1 or any(first < number for other, first in first_of.items() if other != key):
            return None
        items = [(number, item) for item in line_items(rest)] if rest.strip() else items_after(number)
        entries = listed_entries(items)
        if entries is None:
            return None
        spoken = frozenset(other for other in first_of if other != key)
        named = sum(names_speaker(entry.name, spoken) is not None for entry in entries)
        return entries if named * 2 > len(entries) else None

    headers = {
        number: entries
        for number, key, _, rest in labelled
        if (entries := header_entries(number, key, rest)) is not None
    }
    header_keys = {key for number, key, _, _ in labelled if number in headers}
    spoken = frozenset(first_of.keys() - header_keys)
    starts = [(number, key) for number, key, _, _ in labelled]
    labels: dict[str, str] = {}
    for number, key, spelled, _ in labelled:
        if number not in headers:
            labels.setdefault(key, spelled)
    ends = [number - 1 for number, _ in starts[1:]] + ([len(lines)] if starts else [])
    return ParsedTranscript(
        text="".join(f"{line}\n" for line in lines),
        turns=tuple(
            Turn(first, last, key) for (first, key), last in zip(starts, ends, strict=True) if first not in headers
        ),
        labels=labels,
        attendees=tuple(
            Attendee(entry.line, entry.entry, entry.name, entry.role, names_speaker(entry.name, spoken))
            for entries in headers.values()
            for entry in entries
        ),
    )
