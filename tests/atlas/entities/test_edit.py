import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_new_label_keeps_the_old_one_as_an_alias(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entity `orders`.
    Act: give it the label `sales order`.
    Assert: the old label is an alias, and search finds the entity by both.
    """
    edited = atlas("edit_entity", entity=finished["orders"], change={"kind": "relabel", "label": "sales order"})

    assert edited == {"edited_entity": finished["orders"]}
    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert (found["label"], found["aliases"]) == ("sales order", ["orders"])
    assert [hit["id"] for hit in atlas("search_entities", search="orders")["result"]] == [finished["orders"]]
    assert [hit["id"] for hit in atlas("search_entities", search="Sales Order")["result"]] == [finished["orders"]]


def test_an_alias_can_become_the_label(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entity `orders` with the label `sales order` and the alias `orders`.
    Act: give it the label `orders` again.
    Assert: the two names change roles, and the entity has no third name.
    """
    atlas("edit_entity", entity=finished["orders"], change={"kind": "relabel", "label": "sales order"})

    atlas("edit_entity", entity=finished["orders"], change={"kind": "relabel", "label": "orders"})

    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert (found["label"], found["aliases"]) == ("orders", ["sales order"])


def test_an_edit_changes_the_description_or_adds_aliases(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entity `orders`.
    Act: give it a description, then two aliases.
    Assert: the entity has the description and the aliases.
    """
    atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "what a customer buys"})

    atlas("edit_entity", entity=finished["orders"], change={"kind": "add_aliases", "aliases": ["purchases", "orders"]})

    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert (found["description"], found["aliases"]) == ("what a customer buys", ["purchases"])


def test_an_edit_with_two_changes_or_none_is_refused(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entity `orders`.
    Act: send a relabel that also has a description, then an empty change, then a change with no alias to add.
    Assert: each call fails at the change.
    """
    changes: list[dict[str, object]] = [
        {"kind": "relabel", "label": "a", "description": "b"},
        {},
        {"kind": "add_aliases", "aliases": []},
    ]
    for change in changes:
        with pytest.raises(ToolError, match="change"):
            atlas("edit_entity", entity=finished["orders"], change=change)


def test_two_entities_cannot_have_the_same_label_and_description(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entities `orders` and `customer_account`, with one description for both.
    Act: give `orders` the label of the other.
    Assert: the call fails and names the other entity by its id.
    """
    for name in ("orders", "customer_account"):
        atlas("edit_entity", entity=finished[name], change={"kind": "describe", "description": "the same words"})

    with pytest.raises(ToolError, match=f"{finished['customer_account']} has this label and this description"):
        atlas("edit_entity", entity=finished["orders"], change={"kind": "relabel", "label": "customer_account"})


def test_a_label_and_description_that_differ_only_in_case_are_the_same(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: `customer_account` with the description `the same words`, and `orders` with the label `Customer_Account`.
    Act: give `orders` the description `The Same Words`.
    Assert: the call fails and names the other entity by its id.
    """
    atlas(
        "edit_entity", entity=finished["customer_account"], change={"kind": "describe", "description": "the same words"}
    )
    atlas("edit_entity", entity=finished["orders"], change={"kind": "relabel", "label": "Customer_Account"})

    with pytest.raises(ToolError, match=f"{finished['customer_account']} has this label and this description"):
        atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "The Same Words"})
