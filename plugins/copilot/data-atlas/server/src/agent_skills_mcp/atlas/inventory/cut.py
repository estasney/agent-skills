from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class RangeStart:
    start: int
    line: int


def cut_text_into_ranges(text: str, size: int) -> Iterator[RangeStart]:
    """The start of each range of a text. A range has at most `size` code points."""
    start, line = 0, 1
    while start < len(text):
        next_start = min(start + size, len(text))  # at most `size` code points
        if next_start < len(text) and (line_end := text.rfind("\n", start, next_start)) >= 0:
            next_start = line_end + 1  # stop after last line end
        yield RangeStart(start=start, line=line)
        line += text.count("\n", start, next_start)  # lines this range holds
        start = next_start  # next range starts here
