"""
The transcript parser: it replaces each speaker label at the start of a line with a role, before the store keeps
the text. It is pure: the same text and the same roles give the same stored text.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

from agent_skills_mcp.atlas.units import numbered_lines


def label_grammar() -> str:
    """
    A label: a letter, then at most 39 letters, digits, spaces, `_`, `.`, `'` or `-`. It has at most four words.
    """
    return r"[^\W\d_][\w.' -]{0,39}?"


def labelled_line() -> re.Pattern[str]:
    """
    The start of a line that names its speaker: optional blanks, an optional time in square brackets, the label,
    optional blanks, and a colon that a blank or the end of the line follows.
    """
    return re.compile(rf"(?P<lead>[ \t]*(?:\[[0-9:.,]+\][ \t]*)?)(?P<label>{label_grammar()})[ \t]*:(?=[ \t]|$)")


def label_key(label: str) -> str:
    """Labels that differ only in letter case or blanks name one speaker."""
    return " ".join(label.split()).casefold()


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
            text = " ".join(role.split())
            if re.fullmatch(label_grammar(), text) is None or len(text.split()) > 4:
                problems.append(
                    f"role {position}: a role starts with a letter and has at most 40 letters, digits, spaces, "
                    "'_', '.', \"'\" or '-', in at most four words"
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
    """The text to store, and the role of each speaker in order of first occurrence."""

    text: str
    speakers: tuple[str, ...]


def parse_transcript(text: str, roles: Roles) -> ParsedTranscript:
    """
    Replace the label of each labelled line with its role: the role the user gave, else `Speaker <n>`, numbered in
    order of first occurrence among the labels without a role. A line without a label stays as it is. Lines end
    with a line feed.
    """
    pattern = labelled_line()
    speakers: dict[str, str] = {}
    lines: list[str] = []
    for line in numbered_lines(text):
        found = pattern.match(line)
        if found is None or len(found["label"].split()) > 4:
            lines.append(line)
            continue
        key = label_key(found["label"])
        if key not in speakers:
            numbered = sum(1 for label in speakers if label not in roles.by_label)
            speakers[key] = roles.by_label.get(key, f"Speaker {numbered + 1}")
        lines.append(f"{found['lead']}{speakers[key]}:{line[found.end() :]}")
    return ParsedTranscript(text="".join(f"{line}\n" for line in lines), speakers=tuple(speakers.values()))
