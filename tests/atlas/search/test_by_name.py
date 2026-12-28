from pathlib import Path

import pytest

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
            "name": "customer_account",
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


def test_a_file_is_not_an_entity(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: an ingested folder.
    Act: search for the name of its file.
    Assert: the search finds no entity.
    """
    atlas("ingest_location", root_folder=str(folder))

    assert atlas("search_entities", search="orders.md")["result"] == []
