from itertools import pairwise

import pytest

from agent_skills_mcp.atlas.inventory.ranges import cut_text_into_ranges
from agent_skills_mcp.atlas.tables.files import Content


@pytest.mark.parametrize(
    ("text", "size", "cut"),
    [
        ("one\ntwo\nthree\n", 8, ["one\ntwo\n", "three\n"]),
        ("one\ntwo\n", 100, ["one\ntwo\n"]),
        ("abcdefgh\nij\n", 5, ["abcde", "fgh\n", "ij\n"]),
        ("", 5, []),
    ],
)
def test_a_range_ends_at_its_last_line_end_within_the_size(text: str, size: int, cut: list[str]) -> None:
    """
    Arrange: a text and a range size.
    Act: cut the text into ranges.
    Assert: the text between each start and the next start, or the text end, is the expected range.
    So each range ends at a line end, and a line longer than the size is cut at the size.
    """
    ranges = cut_text_into_ranges(Content(hash="h", text=text), size)

    starts = [each.start for each in ranges]
    assert [text[start:stop] for start, stop in pairwise([*starts, len(text)])] == cut


def test_a_range_knows_the_line_where_it_starts() -> None:
    """
    Arrange: a text of three lines and a size that holds two.
    Act: cut the text into ranges.
    Assert: the second range starts at line 3.
    """
    ranges = cut_text_into_ranges(Content(hash="h", text="one\ntwo\nthree\n"), 8)

    assert [each.line for each in ranges] == [1, 3]
