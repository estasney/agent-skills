from pathlib import Path

import pytest

from tests.atlas.conftest import Atlas


@pytest.mark.parametrize(
    ("text", "size", "count"),
    [
        pytest.param("na\u00efve caf\u00e9 \U0001f600 e\u0301 \u4e2d\u6587\r\nsecond line\n", 20000, 1, id="one range"),
        pytest.param(
            "".join(f"{number} \U0001f600 e\u0301 \u4e2d\n" for number in range(6))
            + "a last line that is longer than the size \U0001f600\U0001f600\U0001f600 and has no line end",
            12,
            12,
            id="several ranges",
        ),
    ],
)
def test_the_ranges_of_a_file_in_order_are_its_whole_text(
    atlas: Atlas, data_dir: Path, tmp_path: Path, text: str, size: int, count: int
) -> None:
    """
    Arrange: a file whose text has characters of two, three and four bytes and a combining character, and a range size.
    Act: ingest the folder and read each range in the order of the R ids.
    Assert: the texts of the ranges, one after the other, are the text of the file.
    Each range starts at the line that the text has there.
    """
    (data_dir / "settings.yaml").write_text(f"atlas_range_max: {size}\n")
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "notes.md").write_bytes(text.encode())
    atlas("ingest_location", root_folder=str(folder))
    listed = sorted((str(each) for each in atlas("list_ranges")["unmarked"]), key=lambda each: int(each[1:]))

    read = [atlas("read_range", range=each) for each in listed]

    parts = [str(each["text"]) for each in read]
    assert len(parts) == count
    assert "".join(parts) == text
    assert [each["line"] for each in read] == ["".join(parts[:before]).count("\n") + 1 for before in range(len(parts))]
