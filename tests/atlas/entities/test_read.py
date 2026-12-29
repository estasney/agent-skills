from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_place_of_a_mention_has_the_file_the_line_and_the_quote(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a finished range where `orders` is on line 3. It is the fourth mention of the range.
    Act: get the mentions of its entity.
    Assert: the one place has the entity, the M id of its mention, the path, the line and the quote.
    """
    [place] = atlas("get_mentions", entities=[finished["orders"]])["result"]

    assert place == {
        "entity": finished["orders"],
        "mention": "M4",
        "file": str(folder / "docs" / "orders.md"),
        "line": 3,
        "quote": "orders",
    }


def test_a_place_in_the_second_range_of_a_file_has_the_line_of_the_file(
    atlas: Atlas, data_dir: Path, tmp_path: Path
) -> None:
    """
    Arrange: a file of two ranges. The first range has three lines with characters of more than one byte.
    `journal` is on the second line of the second range, which is line 5 of the file.
    Act: mark `journal` in the second range, resolve it, and get the mentions of its entity.
    Assert: the second range starts at line 4, and the one place has the path of the file, line 5 and the quote.
    """
    (data_dir / "settings.yaml").write_text("atlas_range_max: 40\n")
    folder = tmp_path / "books"
    folder.mkdir()
    lines = [
        "# Caf\u00e9 \U0001f600\n",
        "e\u0301 \u4e2d\u6587\n",
        "third line\n",
        "The ledger table.\n",
        "It joins the journal.\n",
    ]
    (folder / "books.md").write_bytes("".join(lines).encode())
    atlas("ingest_location", root_folder=str(folder))
    second = atlas("read_range", range="R2")

    atlas("mark_range", marks={"range": "R2", "directives": ["text=journal"], "complete": True})
    [journal] = atlas("create_entities", entities=[{"label": "journal", "description": "a table"}])["entities_created"]
    atlas("resolve_mentions", range="R2", resolutions=[{"mention": "M1", "entity": journal["id"]}])
    places = atlas("get_mentions", entities=[journal["id"]])["result"]

    assert (second["line"], second["text"]) == (4, "".join(lines[3:]))
    assert places == [
        {
            "entity": journal["id"],
            "mention": "M1",
            "file": str(folder / "books.md"),
            "line": 5,
            "quote": "journal",
        }
    ]


def test_a_merged_id_is_a_redirect_to_the_kept_entity(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: `customer account` merged into `customer_account`.
    Act: get the kept id and the merged id.
    Assert: both results are the kept entity, and only the result for the merged id has `redirected_from`.
    """
    kept, other = finished["customer_account"], finished["customer account"]
    atlas("merge_entities", entities=[kept, other])
    entity = {
        "label": "customer_account",
        "description": "the customer_account of the shop",
        "aliases": ["customer account"],
        "files": [],
    }

    own, redirected = atlas("get_entities", entities=[kept, other])["result"]

    assert own == {"id": kept, **entity}
    assert redirected == {"id": kept, "redirected_from": other, **entity}


def test_an_unknown_entity_fails(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a database without Q99.
    Act: get Q99.
    Assert: the call fails.
    """
    with pytest.raises(ToolError, match="is not an entity"):
        atlas("get_entities", entities=["Q99"])["result"]


def test_an_id_with_another_letter_is_refused(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a database with a mention M1.
    Act: get the entity `M1`.
    Assert: the call fails at the id.
    """
    with pytest.raises(ToolError, match=r'^entities\[0\] is "M1"'):
        atlas("get_entities", entities=["M1"])["result"]
