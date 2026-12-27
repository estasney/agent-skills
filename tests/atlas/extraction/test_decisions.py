import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_create_with_the_label_and_description_of_an_entity_matches_it(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with two items.
    Act: create an entity for one item, then send the same create for both.
    Assert: both items are the first entity.
    """
    atlas("mark", range=range_id, directives=["text=customer_account", "text=customer%20account"])
    atlas("commit", range=range_id)
    first = atlas("resolve", range=range_id, decisions=[{"item": "M1", "label": "account", "description": "a buyer"}])

    both = atlas(
        "resolve",
        range=range_id,
        decisions=[{"item": item, "label": "account", "description": "a buyer"} for item in ("M1", "M2")],
    )

    entity = first["decided"][0]["entity"]
    assert both == {"decided": [{"item": "M1", "entity": entity}, {"item": "M2", "entity": entity}], "undecided": []}


def test_two_equal_creates_in_one_call_are_one_entity(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with two items.
    Act: create an entity with the same label and description for both items in one call.
    Assert: both items are the same entity.
    """
    atlas("mark", range=range_id, directives=["text=customer_account", "text=customer%20account"])
    atlas("commit", range=range_id)
    create = {"label": "account", "description": "a buyer"}

    resolved = atlas("resolve", range=range_id, decisions=[{"item": "M1", **create}, {"item": "M2", **create}])

    first, second = resolved["decided"]
    assert first["entity"] == second["entity"]


def test_a_decision_on_an_unknown_item_or_entity_fails_and_writes_nothing(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one item.
    Act: decide the item and an item that is not there, then match an entity that is not there.
    Assert: both calls fail and the item is still undecided.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)
    create = {"item": "M1", "label": "header", "description": "a table"}

    with pytest.raises(ToolError, match="M9 is not an item of this range"):
        atlas("resolve", range=range_id, decisions=[create, {**create, "item": "M9"}])
    with pytest.raises(ToolError, match="Q99 is not an entity"):
        atlas("resolve", range=range_id, decisions=[{"item": "M1", "entity": "Q99"}])

    assert atlas("search_entities", search="header")["result"] == []


def test_a_revise_changes_the_decision_of_a_finished_item(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a finished range where `customer account` and `customer_account` are two entities.
    Act: revise the item of `customer account` to the other entity.
    Assert: the other entity has both mentions and the name as an alias.
    """
    [mention] = atlas("get_mentions", entities=[finished["customer account"]])["result"]

    revised = atlas("revise", decisions=[{"item": mention["item"], "entity": finished["customer_account"]}])["result"]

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

    with pytest.raises(ToolError, match="M1 is not an item of a finished range"):
        atlas("revise", decisions=[{"item": "M1", "label": "header", "description": "a table"}])["result"]
