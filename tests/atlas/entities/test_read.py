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
