"""Units: numbered lines of one document at one revision, and how a document is cut into them."""

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class Window:
    """Numbered lines of one document at one revision."""

    document: str
    revision: str
    first_line: int
    last_line: int


@dataclass(frozen=True)
class SourceUnit:
    """The lines that one agent was given. The ledger supplies them, so an agent cannot cite another document."""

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
        """The lines of the unit without their text."""
        return Window(
            document=self.document, revision=self.revision, first_line=self.first_line, last_line=self.last_line
        )


def document_revision(text: str) -> str:
    """The revision of a document is a hash of its text. A document that is gone has the revision of the empty text."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def numbered_lines(text: str) -> list[str]:
    """Splits only at line feeds, as git and grep count lines, and drops the carriage return of a CRLF ending."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


def window_end(lines: list[str], start: int, max_lines: int) -> int:
    """
    The index after the last line of the window that begins at `start`. The window ends at the last blank line
    in its second half, so a window rarely cuts a statement or a paragraph in two.
    """
    hard_end = min(start + max_lines, len(lines))
    if hard_end == len(lines):
        return hard_end
    for end in range(hard_end, start + max_lines // 2, -1):
        if lines[end - 1].strip() == "":
            return end
    return hard_end


def split_into_units(document: str, text: str, max_lines: int) -> tuple[SourceUnit, ...]:
    """
    Cuts one document into windows of at most `max_lines` lines. Every unit carries the document's revision,
    a hash of its whole text, and the document's own line numbers. A window of blank lines is left out.
    """
    if max_lines < 1:
        raise ValueError(f"max_lines must be at least 1, not {max_lines}")
    revision = document_revision(text)
    lines = numbered_lines(text)
    units: list[SourceUnit] = []
    start = 0
    while start < len(lines):
        end = window_end(lines, start, max_lines)
        window = tuple(lines[start:end])
        if any(line.strip() for line in window):
            units.append(SourceUnit(document=document, revision=revision, first_line=start + 1, lines=window))
        start = end
    return tuple(units)
