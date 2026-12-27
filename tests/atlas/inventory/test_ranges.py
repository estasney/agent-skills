import pytest

from agent_skills_mcp.atlas.inventory.files import FileContent
from agent_skills_mcp.atlas.inventory.ranges import cut_text_into_ranges
from agent_skills_mcp.atlas.tables.entities import File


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
    Assert: each range ends at a line end, and a line longer than the size is cut at the size.
    """
    ranges = cut_text_into_ranges(File(path="notes.md", hash="h", listed=True), FileContent(hash="h", text=text), size)

    assert [each.text for each in ranges] == cut
    assert [each.start for each in ranges] == [text.index(part) for part in cut]


def test_a_range_knows_the_line_where_it_starts() -> None:
    """
    Arrange: a text of three lines and a size that holds two.
    Act: cut the text into ranges.
    Assert: the second range starts at line 3.
    """
    ranges = cut_text_into_ranges(
        File(path="notes.md", hash="h", listed=True), FileContent(hash="h", text="one\ntwo\nthree\n"), 8
    )

    assert [each.line for each in ranges] == [1, 3]
