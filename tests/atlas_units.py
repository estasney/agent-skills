from collections.abc import Iterable

from agent_skills_mcp.atlas.ledger import Unplanned
from agent_skills_mcp.atlas.plan import Batch, Slice
from agent_skills_mcp.atlas.units import (
    DocumentText,
    Reader,
    ReaderName,
    ReaderVersion,
    SourceUnit,
    document_revision,
    numbered_lines,
)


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


def batches_of(unplanned: Iterable[Unplanned], max_lines: int) -> list[Batch]:
    """One batch per document, cut into windows of at most `max_lines`."""
    return [
        Batch(
            name=found.document,
            slices=tuple(
                Slice(document=found.document, first_line=unit.first_line, last_line=unit.last_line)
                for unit in split_into_units(found.document, "\n".join(found.lines) + "\n", max_lines)
            ),
        )
        for found in unplanned
    ]


def read_by_extractor() -> tuple[ReaderVersion, ...]:
    """The readers of a document that the first version of the extractor reads."""
    return (ReaderVersion(reader=ReaderName.extractor, version=1),)


def code_text(document: str, text: str, about: str) -> DocumentText:
    """The text of a code file that the first version of the extractor reads."""
    return DocumentText(document, text, about, "code", Reader.agent, read_by_extractor())
