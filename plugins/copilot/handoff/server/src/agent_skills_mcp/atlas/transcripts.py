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
class ParsedTranscript:
    """The text to store, its turns, and each label key with the label as its first line spells it, in that order."""

    text: str
    turns: tuple[Turn, ...]
    labels: Mapping[str, str]


def parse_transcript(text: str, listed: AbstractSet[str]) -> ParsedTranscript:
    """
    The text in NFC with a line feed after each line, and its turns. A labelled line starts a turn; the lines after
    it without a label belong to it. Lines before the first label belong to no turn. `listed`: the label keys that
    the user listed, which are labels at any length and of any characters, and are matched before the grammar.
    """
    general = labelled_line(label_grammar())
    any_label = labelled_line(".+?")
    lines = numbered_lines(unicodedata.normalize("NFC", text))
    starts: list[tuple[int, str]] = []
    labels: dict[str, str] = {}
    for number, line in enumerate(lines, start=1):
        spelled = listed_label(line, any_label, listed) if listed else None
        if spelled is None:
            found = general.match(line)
            if found is None or len(found["label"].split()) > word_limit():
                continue
            spelled = found["label"].strip()
        key = label_key(spelled)
        starts.append((number, key))
        labels.setdefault(key, spelled)
    ends = [number - 1 for number, _ in starts[1:]] + ([len(lines)] if starts else [])
    return ParsedTranscript(
        text="".join(f"{line}\n" for line in lines),
        turns=tuple(Turn(first, last, key) for (first, key), last in zip(starts, ends, strict=True)),
        labels=labels,
    )
