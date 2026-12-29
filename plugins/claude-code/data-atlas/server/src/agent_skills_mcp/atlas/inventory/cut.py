from collections.abc import Iterator


def cut_text_into_ranges(text: str, size: int) -> Iterator[int]:
    """The start of each range of a text. A range has at most `size` code points."""
    start = 0
    while start < len(text):
        next_start = min(start + size, len(text))  # at most `size` code points
        if next_start < len(text) and (line_end := text.rfind("\n", start, next_start)) >= 0:
            next_start = line_end + 1  # stop after last line end
        yield start
        start = next_start  # next range starts here
