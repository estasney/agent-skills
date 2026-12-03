import hashlib

from agent_skills_mcp.atlas.submission import SourceUnit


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
