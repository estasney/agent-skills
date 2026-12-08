"""
The transcript parser: it puts the text in NFC with a line feed after each line, and finds the speaker label of each
line and the turns that the labels start. The store keeps the text with its labels. It is pure: the same text gives
the same stored text and the same turns.
"""

import re
import unicodedata
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from agent_skills_mcp.atlas.units import numbered_lines


def label_grammar() -> str:
    """A label: a letter, then at most 59 letters, digits, spaces, `_`, `.`, `,`, `'` or `-`."""
    return r"[^\W\d_][\w.,' -]{0,59}?"


def labelled_line() -> re.Pattern[str]:
    """
    The start of a line that names its speaker: optional blanks; an optional time, in square brackets or followed
    by a blank; an optional `**`; the label, optionally in square brackets; an optional note in parentheses; the
    closing `**` before or after the colon when it opened; and a colon that a blank or the end of the line follows.
    """
    time = r"\[[0-9:.,]+\][ \t]*|\d{1,2}(?::\d{2}){1,2}(?:[.,]\d+)?[ \t]+"
    return re.compile(
        rf"(?P<lead>[ \t]*(?:{time})?)(?P<open>\*\*)?(?P<bracket>\[)?(?P<label>{label_grammar()})(?(bracket)\])"
        r"(?P<note>[ \t]*\([^()\n]{0,60}\))?(?(open)(?P<mid>\*\*)?)[ \t]*:(?(open)(?(mid)|\*\*))(?=[ \t]|$)"
    )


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
class ParsedTranscript:
    """The text to store, its turns, and each label key with the label as its first line spells it, in that order."""

    text: str
    turns: tuple[Turn, ...]
    labels: Mapping[str, str]


def parse_transcript(text: str, listed: AbstractSet[str]) -> ParsedTranscript:
    """
    The text in NFC with a line feed after each line, and its turns. A labelled line starts a turn; the lines after
    it without a label belong to it. Lines before the first label belong to no turn. `listed`: the label keys that
    the user listed, which are labels at any number of words.
    """
    pattern = labelled_line()
    lines = numbered_lines(unicodedata.normalize("NFC", text))
    starts: list[tuple[int, str]] = []
    labels: dict[str, str] = {}
    for number, line in enumerate(lines, start=1):
        found = pattern.match(line)
        if found is None:
            continue
        key = label_key(found["label"])
        if len(key.split()) > word_limit() and key not in listed:
            continue
        starts.append((number, key))
        labels.setdefault(key, found["label"].strip())
    ends = [number - 1 for number, _ in starts[1:]] + ([len(lines)] if starts else [])
    return ParsedTranscript(
        text="".join(f"{line}\n" for line in lines),
        turns=tuple(Turn(first, last, key) for (first, key), last in zip(starts, ends, strict=True)),
        labels=labels,
    )
