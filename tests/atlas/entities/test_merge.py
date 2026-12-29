from pathlib import Path

from tests.atlas.conftest import Atlas


def test_a_merge_keeps_the_lowest_id(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: the entities `customer_account` and `customer account`.
    Act: merge them.
    Assert: the first one has the name and the mentions of the other, and the other id redirects to it.
    """
    kept, other = finished["customer_account"], finished["customer account"]

    merged = atlas("merge_entities", entities=[other, kept])

    assert (merged["id"], merged["aliases"]) == (kept, ["customer account"])
    assert [found["id"] for found in atlas("get_entities", entities=[other])["result"]] == [kept]
    assert [place["entity"] for place in atlas("get_mentions", entities=[other])["result"]] == [kept, kept]
    assert [hit["id"] for hit in atlas("search_entities", search="customer account")["result"]] == [kept]


def test_a_second_merge_and_a_merge_of_a_merged_entity_redirect_to_the_kept_one(
    atlas: Atlas, finished: dict[str, str]
) -> None:
    """
    Arrange: `customer account` merged into `customer_account`, and `SalesOrderHeader` merged into `orders`.
    Act: merge the two merged ids.
    Assert: all four ids redirect to `customer_account`, which has the names of the others.
    """
    atlas("merge_entities", entities=[finished["customer_account"], finished["customer account"]])
    atlas("merge_entities", entities=[finished["SalesOrderHeader"], finished["orders"]])

    merged = atlas("merge_entities", entities=[finished["customer account"], finished["orders"]])

    assert (merged["label"], merged["aliases"]) == (
        "customer_account",
        ["SalesOrderHeader", "customer account", "orders"],
    )
    found = atlas("get_entities", entities=list(finished.values()))["result"]
    assert [each["id"] for each in found] == [finished["customer_account"]] * 4


def test_a_merge_moves_the_linked_files_to_the_kept_entity(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a file linked to the entity with the higher id of two.
    Act: merge the two entities.
    Assert: the kept entity has the file.
    """
    path = str(folder / "docs" / "orders.md")
    lower, higher = sorted((finished["customer_account"], finished["customer account"]), key=lambda each: int(each[1:]))
    atlas("edit_entity", entity=higher, change={"kind": "link_files", "files": [path]})

    kept = atlas("merge_entities", entities=[lower, higher])

    assert (kept["id"], [file["path"] for file in kept["files"]]) == (lower, [path])


def test_the_kept_entity_can_take_the_label_and_the_description_of_a_merged_one(
    atlas: Atlas, finished: dict[str, str]
) -> None:
    """
    Arrange: `customer account` merged into `customer_account`.
    Act: give the kept entity the label of the merged one, then its description.
    Assert: both edits pass, and the kept entity has that label and that description.
    """
    kept, other = finished["customer_account"], finished["customer account"]
    atlas("merge_entities", entities=[kept, other])

    atlas("edit_entity", entity=kept, change={"kind": "relabel", "label": "customer account"})
    edited = atlas(
        "edit_entity", entity=kept, change={"kind": "describe", "description": "the customer account of the shop"}
    )

    assert (edited["label"], edited["description"]) == ("customer account", "the customer account of the shop")
