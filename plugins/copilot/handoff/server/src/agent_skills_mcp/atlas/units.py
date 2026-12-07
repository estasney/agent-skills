import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True)
class Window:
    """Numbered lines of one document revision."""

    document: str
    revision: str
    first_line: int
    last_line: int


@dataclass(frozen=True)
class SourceUnit:
    """Lines given to an agent."""

    document: str
    revision: str
    first_line: int
    lines: tuple[str, ...]

    @property
    def last_line(self) -> int:
        return self.first_line + len(self.lines) - 1

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def window(self) -> Window:
        """Lines without text."""
        return Window(
            document=self.document, revision=self.revision, first_line=self.first_line, last_line=self.last_line
        )


def document_revision(text: str) -> str:
    """Text hash."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Reader(StrEnum):
    """Who extracts the claims of a document."""

    agent = "agent"
    script = "script"


@dataclass(frozen=True)
class DocumentText:
    document: str
    text: str
    about: str
    reader: Reader = Reader.agent

    @property
    def revision(self) -> str:
        return document_revision(self.text)


def numbered_lines(text: str) -> list[str]:
    """LF only. Strip CR."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


def names_identifier(lines: Sequence[str], identifier: str) -> bool:
    """A line holds the identifier as a whole word: no letter, digit or underscore touches it."""
    whole = re.compile(rf"(?<!\w){re.escape(identifier)}(?!\w)")
    return any(whole.search(line) for line in lines)
