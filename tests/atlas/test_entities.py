from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_search_that_equals_a_name_returns_only_that_name(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entities `customer_account` and `customer account`.
    Act: search for `Customer_Account` with other case and extra white space.
    Assert: the one entity with that name is the only result.
    """
    hits = atlas("search_entities", search="  Customer_ACCOUNT ")["result"]

    assert hits == [
        {
            "id": finished["customer_account"],
            "label": "customer_account",
            "description": "the customer_account of the shop",
            "match": "customer_account",
        }
    ]


@pytest.mark.parametrize(
    ("search", "labels"),
    [
        ("customerAccount", {"customer_account", "customer account"}),
        ("order", {"orders"}),
        ("sales order headers", {"SalesOrderHeader"}),
    ],
)
def test_a_search_that_equals_no_name_returns_similar_names(
    atlas: Atlas, finished: dict[str, str], search: str, labels: set[str]
) -> None:
    """
    Arrange: the entities of a finished range. Two of them have names with the same trigrams.
    Act: search for a name that no entity has.
    Assert: the first result is an entity with the most similar name.
    """
    hits = atlas("search_entities", search=search)["result"]

    assert hits[0]["label"] in labels


def test_a_search_for_an_unlike_name_returns_nothing(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entities of a finished range.
    Act: search for a name that shares no part with them.
    Assert: there is no result.
    """
    assert atlas("search_entities", search="zebra")["result"] == []


def test_search_finds_a_file_by_its_name(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a surveyed folder.
    Act: search for the name of its file.
    Assert: the result is the file with its path as the label.
    """
    atlas("list_inventory", location=str(folder))

    [hit] = atlas("search_entities", search="orders.md")["result"]

    assert (hit["label"], hit["description"]) == (str(folder / "docs" / "orders.md"), "file in the inventory")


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
    with pytest.raises(ToolError, match=r"entities\.0"):
        atlas("get_entities", entities=["M1"])["result"]


def test_a_merge_keeps_the_lowest_id(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entities `customer_account` and `customer account`.
    Act: merge them.
    Assert: the first one has the name and the mentions of the other, and the other id leads to it.
    """
    kept, other = finished["customer_account"], finished["customer account"]

    merged = atlas("merge_entities", entities=[other, kept])

    assert (merged["id"], merged["aliases"]) == (kept, ["customer account"])
    assert atlas("get_entities", entities=[other])["result"] == [merged]
    assert [mention["entity"] for mention in atlas("get_mentions", entities=[other])["result"]] == [kept, kept]
    assert [hit["id"] for hit in atlas("search_entities", search="customer account")["result"]] == [kept]


def test_a_second_merge_and_a_merge_of_a_merged_entity_lead_to_the_kept_one(
    atlas: Atlas, finished: dict[str, str]
) -> None:
    """
    Arrange: `customer account` merged into `customer_account`, and `SalesOrderHeader` merged into `orders`.
    Act: merge the two merged ids.
    Assert: all four ids lead to `customer_account`, which has the names of the others.
    """
    atlas("merge_entities", entities=[finished["customer_account"], finished["customer account"]])
    atlas("merge_entities", entities=[finished["SalesOrderHeader"], finished["orders"]])

    merged = atlas("merge_entities", entities=[finished["customer account"], finished["orders"]])

    assert (merged["label"], merged["aliases"]) == (
        "customer_account",
        ["SalesOrderHeader", "customer account", "orders"],
    )
    assert atlas("get_entities", entities=list(finished.values()))["result"] == [merged] * 4


def test_a_file_cannot_be_merged(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a file in the inventory and an entity.
    Act: merge them.
    Assert: the call fails and names the file.
    """
    [file] = atlas("search_entities", search="orders.md")["result"]

    with pytest.raises(ToolError, match=f"{file['id']} is a file"):
        atlas("merge_entities", entities=[file["id"], finished["orders"]])


def test_a_new_label_keeps_the_old_one_as_an_alias(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entity `orders`.
    Act: give it the label `sales order`.
    Assert: the old label is an alias, and search finds the entity by both.
    """
    edited = atlas("edit_entity", entity=finished["orders"], change={"label": "sales order"})

    assert (edited["label"], edited["aliases"]) == ("sales order", ["orders"])
    assert [hit["id"] for hit in atlas("search_entities", search="orders")["result"]] == [finished["orders"]]
    assert [hit["id"] for hit in atlas("search_entities", search="Sales Order")["result"]] == [finished["orders"]]


def test_an_edit_changes_the_description_or_adds_aliases(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entity `orders`.
    Act: give it a description, then two aliases.
    Assert: the entity has the description and the aliases.
    """
    atlas("edit_entity", entity=finished["orders"], change={"description": "what a customer buys"})

    edited = atlas("edit_entity", entity=finished["orders"], change={"aliases": ["purchases", "orders"]})

    assert (edited["description"], edited["aliases"]) == ("what a customer buys", ["purchases"])


def test_an_edit_with_two_changes_or_none_is_refused(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entity `orders`.
    Act: send a change with a label and a description, then an empty change.
    Assert: both calls fail at the change.
    """
    changes: list[dict[str, object]] = [{"label": "a", "description": "b"}, {}, {"aliases": []}]
    for change in changes:
        with pytest.raises(ToolError, match="change"):
            atlas("edit_entity", entity=finished["orders"], change=change)


def test_a_file_takes_aliases_only(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a file in the inventory.
    Act: give it a label, then an alias.
    Assert: the label is refused and the alias is added.
    """
    atlas("list_inventory", location=str(folder))
    [file] = atlas("search_entities", search="orders.md")["result"]

    with pytest.raises(ToolError, match="takes aliases only"):
        atlas("edit_entity", entity=file["id"], change={"label": "the orders document"})
    edited = atlas("edit_entity", entity=file["id"], change={"aliases": ["the orders document"]})

    assert edited["aliases"] == ["orders.md", "the orders document"]


def test_two_entities_cannot_have_the_same_label_and_description(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entities `orders` and `customer_account`, with one description for both.
    Act: give `orders` the label of the other.
    Assert: the call fails.
    """
    for name in ("orders", "customer_account"):
        atlas("edit_entity", entity=finished[name], change={"description": "the same words"})

    with pytest.raises(ToolError, match="UNIQUE"):
        atlas("edit_entity", entity=finished["orders"], change={"label": "customer_account"})
