from pathlib import Path

from tests.atlas.conftest import Atlas


def test_the_list_has_each_mention_without_an_entity_with_its_quotes(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with two marked names. One name is marked in two places with two exact texts.
    Act: list the unresolved mentions, resolve one, and list them again.
    Assert: the first list has both mentions with their quotes. The second list has only the one without an entity.
    """
    atlas(
        "mark_range",
        marks={
            "range": range_id,
            "directives": ["text=Orders", "text=has%20-,orders", "text=SalesOrderHeader"],
            "complete": True,
        },
    )
    [created] = atlas("create_entities", entities=[{"label": "orders", "description": "what a customer buys"}])[
        "entities_created"
    ]

    before = atlas("list_unresolved_mentions", range=range_id)["result"]
    atlas("resolve_mentions", range=range_id, resolutions=[{"mention": "M1", "entity": created["id"]}])
    after = atlas("list_unresolved_mentions", range=range_id)["result"]

    assert [(mention["id"], mention["quotes"]) for mention in before] == [
        ("M1", ["Orders", "orders"]),
        ("M2", ["SalesOrderHeader"]),
    ]
    assert [mention["id"] for mention in after] == ["M2"]


def test_a_mention_gets_the_entities_with_a_similar_name_as_candidates(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: an entity `customer_account`, and a new file that says `CustomerAccounts` and `Invoices`.
    Act: mark both names and list the unresolved mentions.
    Assert: the entity is a candidate of the mention with the similar name, with its label and its description.
    The other mention has no candidate.
    """
    (folder / "new.md").write_text("CustomerAccounts are synced nightly with Invoices.\n")
    atlas("ingest_location", root_folder=str(folder))
    (new,) = atlas("list_pending_ranges", root_folder=str(folder))["unmarked"]
    atlas(
        "mark_range", marks={"range": new, "directives": ["text=CustomerAccounts", "text=Invoices"], "complete": True}
    )

    accounts, invoices = atlas("list_unresolved_mentions", range=new)["result"]

    candidates = {str(candidate["id"]): candidate for candidate in accounts["candidates"]}
    assert candidates[finished["customer_account"]] == {
        "id": finished["customer_account"],
        "label": "customer_account",
        "description": "the customer_account of the shop",
    }
    assert len(invoices["candidates"]) == 0
