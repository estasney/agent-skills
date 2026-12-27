import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_decision_on_an_unknown_item_or_entity_fails_and_writes_nothing(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one item.
    Act: decide the item and an item that is not there, then match an entity that is not there.
    Assert: both calls fail and the item is still undecided.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)
    create = {"kind": "create", "item": "M1", "label": "header", "description": "a table"}

    with pytest.raises(ToolError, match="M9 is not an item of this range"):
        atlas("resolve", range=range_id, decisions=[create, {**create, "item": "M9", "label": "detail"}])
    with pytest.raises(ToolError, match="Q99 is not an entity"):
        atlas("resolve", range=range_id, decisions=[{"kind": "match", "item": "M1", "entity": "Q99"}])

    assert atlas("search_entities", search="header")["result"] == []


def test_a_revise_changes_the_decision_of_a_finished_item(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a finished range where `customer account` and `customer_account` are two entities.
    Act: revise the item of `customer account` to the other entity.
    Assert: the other entity has both mentions and the name as an alias.
    """
    [mention] = atlas("get_mentions", entities=[finished["customer account"]])["result"]

    match = {"kind": "match", "item": mention["item"], "entity": finished["customer_account"]}

    revised = atlas("revise", decisions=[match])["result"]

    assert revised == [{"item": mention["item"], "entity": finished["customer_account"]}]
    assert [each["quote"] for each in atlas("get_mentions", entities=[finished["customer_account"]])["result"]] == [
        "customer_account",
        "customer account",
    ]
    assert atlas("get_entities", entities=[finished["customer_account"]])["result"][0]["aliases"] == [
        "customer account"
    ]


def test_a_revise_of_an_unfinished_item_fails(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one item.
    Act: revise the item.
    Assert: the call fails.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)
    create = {"kind": "create", "item": "M1", "label": "header", "description": "a table"}

    with pytest.raises(ToolError, match="M1 is not an item of a finished range"):
        atlas("revise", decisions=[create])
