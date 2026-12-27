from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_mentions_have_the_file_the_line_and_the_quote(atlas: Atlas, folder: Path, finished: dict[str, str]) -> None:
    """
    Arrange: a finished range where `orders` is on line 3.
    Act: get the mentions of its entity.
    Assert: the mention has the path, the line and the quote.
    """
    [mention] = atlas("get_mentions", entities=[finished["orders"]])["result"]

    assert (mention["file"], mention["line"], mention["quote"]) == (str(folder / "docs" / "orders.md"), 3, "orders")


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
    Arrange: a database with an item M1.
    Act: get the entity `M1`.
    Assert: the call fails at the id.
    """
    with pytest.raises(ToolError, match=r'^entities\[0\] is "M1"'):
        atlas("get_entities", entities=["M1"])["result"]
