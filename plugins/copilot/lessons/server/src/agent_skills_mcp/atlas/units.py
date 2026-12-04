import hashlib
from dataclasses import dataclass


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


@dataclass(frozen=True)
class DocumentText:
    document: str
    text: str

    @property
    def revision(self) -> str:
        return document_revision(self.text)


def numbered_lines(text: str) -> list[str]:
    """LF only. Strip CR."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


def window_end(lines: list[str], start: int, max_lines: int) -> int:
    """Prefer blank line."""
    hard_end = min(start + max_lines, len(lines))
    if hard_end == len(lines):
        return hard_end
    for end in range(hard_end, start + max_lines // 2, -1):
        if lines[end - 1].strip() == "":
            return end
    return hard_end


def split_into_units(document: str, text: str, max_lines: int) -> tuple[SourceUnit, ...]:
    """Windows of at most `max_lines`, blank windows left out."""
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
