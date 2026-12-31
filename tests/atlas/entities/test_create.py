import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_create_gives_each_new_entity_its_id_in_the_order_of_the_call(atlas: Atlas) -> None:
    """
    Arrange: a database with no entity.
    Act: create two entities with one label and two descriptions.
    Assert: the reply has the two Q ids in the order of the call, and a search by the label finds both.
    """
    created = atlas(
        "create_entities",
        entities=[
            {"label": "Ledger", "description": "a table"},
            {"label": "Ledger", "description": "a book of accounts"},
        ],
    )

    assert created == {"entities_created": [{"id": "Q1", "label": "Ledger"}, {"id": "Q2", "label": "Ledger"}]}
    assert [hit["description"] for hit in atlas("search_entities", search="ledger")["result"]] == [
        "a table",
        "a book of accounts",
    ]


def test_a_create_with_the_label_and_description_of_an_entity_fails_and_writes_nothing(atlas: Atlas) -> None:
    """
    Arrange: the entity `Ledger`, `a table`.
    Act: create `ledger`, `A Table`, which differs only in case, and a new entity in one call.
    Assert: the call fails, the error names `Ledger` by its id, and the new entity is not stored.
    """
    [ledger] = atlas("create_entities", entities=[{"label": "Ledger", "description": "a table"}])["entities_created"]

    with pytest.raises(ToolError) as refused:
        atlas(
            "create_entities",
            entities=[
                {"label": "ledger", "description": "A Table"},
                {"label": "order", "description": "what a customer buys"},
            ],
        )

    assert str(refused.value) == f"{ledger['id']} has the label Ledger and this description"
    assert atlas("search_entities", search="order")["result"] == []


def test_two_equal_new_entities_in_one_call_fail_and_write_nothing(atlas: Atlas) -> None:
    """
    Arrange: a database with no entity.
    Act: create `Account`, `a buyer` and `account`, `A Buyer` in one call.
    Assert: the call fails at the argument, and no entity is stored.
    """
    with pytest.raises(ToolError, match=r"^entities: 2 new entities have the label account and the same description"):
        atlas(
            "create_entities",
            entities=[
                {"label": "Account", "description": "a buyer"},
                {"label": "account", "description": "A Buyer"},
            ],
        )

    assert atlas("search_entities", search="account")["result"] == []


def test_a_create_with_the_label_and_description_of_a_merged_entity_names_the_kept_one(
    atlas: Atlas, finished: dict[str, str]
) -> None:
    """
    Arrange: `orders` merged into `SalesOrderHeader`.
    Act: create an entity with the label and the description of `orders`.
    Assert: the call fails and the error names `SalesOrderHeader` by its id.
    """
    kept = finished["SalesOrderHeader"]
    atlas("merge_entities", entities=[kept, finished["orders"]])

    with pytest.raises(ToolError, match=f"^{kept} has the label orders and this description"):
        atlas("create_entities", entities=[{"label": "orders", "description": "the orders of the shop"}])
