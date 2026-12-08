"""
The transcript parser: it replaces each speaker label at the start of a line with a role, before the store keeps
the text. It is pure: the same text and the same roles give the same stored text.
"""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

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
    """A matched label of more words is a label only when the user gave it a role."""
    return 6


def label_key(label: str) -> str:
    """Labels that differ only in letter case, blanks or Unicode composition name one speaker."""
    return unicodedata.normalize("NFC", " ".join(unicodedata.normalize("NFC", label).split()).casefold())


def is_numbered_speaker(role: str) -> bool:
    return re.fullmatch(r"speaker \d+", label_key(role)) is not None


@dataclass(frozen=True)
class Roles:
    """The role that the user gave for each label, by label key. Checked: each role is a label of its own."""

    by_label: Mapping[str, str]

    @classmethod
    def parse(cls, given: Mapping[str, str]) -> Self:
        """Refuses a role that is not a label, a numbered speaker as a role, and two roles for one label."""
        problems: list[str] = []
        by_label: dict[str, str] = {}
        for position, (label, role) in enumerate(sorted(given.items()), start=1):
            text = " ".join(unicodedata.normalize("NFC", role).split())
            if re.fullmatch(label_grammar(), text) is None or len(text.split()) > word_limit():
                problems.append(
                    f"role {position}: a role starts with a letter and has at most 60 letters, digits, spaces, "
                    f"'_', '.', ',', \"'\" or '-', in at most {word_limit()} words"
                )
            elif is_numbered_speaker(text):
                problems.append(f"role {position}: 'speaker <number>' is the role of a label without a role")
            elif by_label.setdefault(label_key(label), text) != text:
                problems.append(f"role {position}: another role is given for the same label")
        if problems:
            raise ValueError("; ".join(problems))
        return cls(by_label)


@dataclass(frozen=True)
class ParsedTranscript:
    """The text to store, the role of each speaker in order of first occurrence, and the count of replaced lines."""

    text: str
    speakers: tuple[str, ...]
    replaced: int


def parse_transcript(text: str, roles: Roles) -> ParsedTranscript:
    """
    Replace the label of each labelled line with its role: the role the user gave, else `Speaker <n>`, numbered in
    order of first occurrence among the labels without a role. The text is in NFC first. Square brackets around
    the label and a note in parentheses after it go with the label. A line without a label stays as it is. Lines
    end with a line feed. Raises `ValueError` when a label with a role still starts a stored line, as when a role
    is another label of the transcript.
    """
    pattern = labelled_line()
    speakers: dict[str, str] = {}
    lines: list[str] = []
    replaced = 0
    for line in numbered_lines(unicodedata.normalize("NFC", text)):
        found = pattern.match(line)
        if found is None:
            lines.append(line)
            continue
        key = label_key(found["label"])
        if len(key.split()) > word_limit() and key not in roles.by_label:
            lines.append(line)
            continue
        if key not in speakers:
            numbered = sum(1 for label in speakers if label not in roles.by_label)
            speakers[key] = roles.by_label.get(key, f"Speaker {numbered + 1}")
        parts = found.groupdict("")
        close = "**" if parts["open"] and not parts["mid"] else ""
        lines.append(f"{parts['lead']}{parts['open']}{speakers[key]}{parts['mid']}:{close}{line[found.end() :]}")
        replaced += 1
    left = sum(
        1
        for line in lines
        if (found := pattern.match(line)) is not None and label_key(found["label"]) in roles.by_label
    )
    if left:
        raise ValueError(
            f"{left} stored lines would still start with a label that has a role: give roles that are not labels "
            "of the transcript"
        )
    return ParsedTranscript(
        text="".join(f"{line}\n" for line in lines), speakers=tuple(speakers.values()), replaced=replaced
    )
