import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


@pytest.fixture
def ledger(atlas: Atlas, range_id: str) -> str:
    """The Q id of the entity `Ledger`, `a table`. It is the first of three mentions of a range at the resolve stage."""
    atlas("mark_range", range=range_id, directives=["text=customer_account", "text=customer%20account", "text=orders"])
    atlas("commit", range=range_id)
    resolved = atlas(
        "resolve",
        range=range_id,
        resolutions=[{"kind": "create", "mention": "M1", "label": "Ledger", "description": "a table"}],
    )
    return str(resolved["resolved"][0]["entity"])


def test_a_create_with_the_label_and_description_of_an_entity_fails_and_writes_nothing(
    atlas: Atlas, range_id: str, ledger: str
) -> None:
    """
    Arrange: a range at the resolve stage with the entity `Ledger` and two unresolved mentions.
    Act: create an entity with the label and the description of `Ledger` for one mention, and a new entity for the other.
    Assert: the call fails, the error names `Ledger` by its id, and the new entity is not stored.
    """
    again = {"kind": "create", "mention": "M2", "label": "Ledger", "description": "a table"}
    new = {"kind": "create", "mention": "M3", "label": "order", "description": "what a customer buys"}

    with pytest.raises(ToolError, match=f"The create for M2 has the label and the description of {ledger}"):
        atlas("resolve", range=range_id, resolutions=[again, new])

    assert atlas("search_entities", search="order")["result"] == []
    assert [mention["id"] for mention in atlas("read_range", range=range_id)["mentions"]] == ["M2", "M3"]


def test_two_equal_creates_in_one_call_fail_and_write_nothing(atlas: Atlas, range_id: str, ledger: str) -> None:
    """
    Arrange: a range at the resolve stage with two unresolved mentions.
    Act: create an entity with the same label and description for both mentions in one call.
    Assert: the call fails, the error names both mentions, and no entity is stored.
    """
    create = {"kind": "create", "label": "buyer", "description": "who pays"}

    with pytest.raises(ToolError, match="resolutions: The creates for M2, M3 have the same label and description"):
        atlas("resolve", range=range_id, resolutions=[{"mention": "M2", **create}, {"mention": "M3", **create}])

    assert atlas("search_entities", search="buyer")["result"] == []
    assert [mention["id"] for mention in atlas("read_range", range=range_id)["mentions"]] == ["M2", "M3"]


def test_a_pair_that_differs_only_in_case_is_the_same_pair(atlas: Atlas, range_id: str, ledger: str) -> None:
    """
    Arrange: a range at the resolve stage with the entity `Ledger`, `a table`, and two unresolved mentions.
    Act: create `ledger`, `A Table` for one mention, then create `Account`, `a buyer` and `account`, `A Buyer` in one call.
    Assert: the first call fails and names `Ledger` by its id, and the second call fails and names both mentions.
    """
    account = {"kind": "create", "mention": "M2", "label": "Account", "description": "a buyer"}

    with pytest.raises(ToolError, match=f"The create for M2 has the label and the description of {ledger}"):
        atlas(
            "resolve",
            range=range_id,
            resolutions=[{"kind": "create", "mention": "M2", "label": "ledger", "description": "A Table"}],
        )
    with pytest.raises(ToolError, match="resolutions: The creates for M2, M3 have the same label and description"):
        atlas(
            "resolve",
            range=range_id,
            resolutions=[account, {"kind": "create", "mention": "M3", "label": "account", "description": "A Buyer"}],
        )


def test_a_create_with_the_label_and_description_of_a_merged_entity_names_the_kept_one(
    atlas: Atlas, finished: dict[str, str]
) -> None:
    """
    Arrange: a finished range where `orders` is merged into `SalesOrderHeader`.
    Act: revise a mention with a create that has the label and the description of `orders`.
    Assert: the call fails and the error names `SalesOrderHeader` by its id.
    """
    kept = finished["SalesOrderHeader"]
    atlas("merge_entities", entities=[kept, finished["orders"]])
    [place] = atlas("get_mentions", entities=[finished["customer account"]])["result"]
    create = {"kind": "create", "mention": place["mention"], "label": "orders", "description": "the orders of the shop"}

    with pytest.raises(
        ToolError, match=f"The create for {place['mention']} has the label and the description of {kept}"
    ):
        atlas("revise", resolutions=[create])
