from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from agent_skills_mcp.atlas.directives import Directive, TextPlace, find_directive_places
from tests.atlas.conftest import TEXT, Atlas


def test_a_read_gives_the_text_of_a_range(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a surveyed folder with one text file.
    Act: list the ranges and read the one that waits for marks.
    Assert: the reply has the R id, the mark stage, the path, the first line and the text.
    """
    atlas("list_inventory", location=str(folder))
    listed = atlas("list_ranges")

    read = atlas("read_range", range="R1")

    assert listed == {"to_mark": ["R1"], "to_resolve": [], "done": 0}
    assert read == {
        "range": "R1",
        "stage": "mark",
        "path": str(folder / "docs" / "orders.md"),
        "line": 1,
        "text": TEXT,
        "items": [],
    }


def test_an_unknown_range_fails(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a surveyed folder with one range.
    Act: read a range with an id of no range.
    Assert: the call fails and names the id.
    """
    with pytest.raises(ToolError, match="R99 is not a range"):
        atlas("read_range", range="R99")


def test_a_mark_gives_one_item_per_name(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with `Orders` and `orders` in its text.
    Act: mark both places.
    Assert: the reply has one item with both quotes.
    """
    marked = atlas("mark", range=range_id, directives=["text=Orders", "text=has%20-,orders"])

    assert [(item["id"], item["quotes"]) for item in marked["items"]] == [("M1", ["Orders", "orders"])]


def test_a_mark_names_each_directive_that_does_not_match_one_place(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range where `customer` is in two places and `invoice` is in none.
    Act: mark both and one name that matches one place.
    Assert: the one name is marked and the reply counts the places of the others.
    """
    marked = atlas("mark", range=range_id, directives=["text=customer", "text=invoice", "text=SalesOrderHeader"])

    assert [item["quotes"] for item in marked["items"]] == [["SalesOrderHeader"]]
    assert marked["unmatched"] == [
        {"directive": "text=customer", "places": 2},
        {"directive": "text=invoice", "places": 0},
    ]


def test_a_second_mark_of_one_place_changes_nothing(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with one marked name.
    Act: mark the same place again and finish the range.
    Assert: the item is the same and the entity has one mention.
    """
    first = atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])

    second = atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])

    assert second == first
    atlas("commit", range=range_id)
    resolved = atlas("resolve", range=range_id, decisions=[{"item": "M1", "label": "header", "description": "a table"}])
    assert len(atlas("get_mentions", entities=[resolved["decided"][0]["entity"]])["result"]) == 1


@pytest.mark.parametrize(
    "directive", ["customer_account", "text=", "text=a,b,c,d,e", "text=well-known", "text=%20name"]
)
def test_a_directive_of_another_form_is_refused(atlas: Atlas, range_id: str, directive: str) -> None:
    """
    Arrange: a range.
    Act: mark with a directive that is not in the form, or whose text begins with white space.
    Assert: the call fails at that directive.
    """
    with pytest.raises(ToolError, match=r"directives\.0"):
        atlas("mark", range=range_id, directives=[directive])


def test_the_resolve_stage_takes_no_marks(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range whose mark stage is committed.
    Act: mark a name.
    Assert: the call fails and names the stage.
    """
    atlas("commit", range=range_id)

    with pytest.raises(ToolError, match="stage resolve"):
        atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])


def test_a_commit_waits_for_every_decision(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with two items, one of them decided.
    Act: commit.
    Assert: the reply names the undecided item and the range stays at the resolve stage.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader", "text=customer_account"])
    atlas("commit", range=range_id)
    resolved = atlas("resolve", range=range_id, decisions=[{"item": "M1", "label": "header", "description": "a table"}])

    committed = atlas("commit", range=range_id)

    assert resolved["undecided"] == ["M2"]
    assert committed == {"undecided": ["M2"]}
    assert atlas("list_ranges") == {"to_mark": [], "to_resolve": [range_id], "done": 0}


def test_a_finished_range_is_done(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a range with every item decided and both stages committed.
    Act: list the ranges and commit the range again.
    Assert: the range is done, no range has work, and the commit is refused.
    """
    assert atlas("list_ranges") == {"to_mark": [], "to_resolve": [], "done": 1}
    with pytest.raises(ToolError, match="The range is done"):
        atlas("commit", range="R1")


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


def test_a_read_at_the_resolve_stage_gives_the_undecided_items(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one marked name.
    Act: read the range.
    Assert: the reply has the resolve stage and the undecided item.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)

    read = atlas("read_range", range=range_id)

    assert read["stage"] == "resolve"
    assert [item["quotes"] for item in read["items"]] == [["SalesOrderHeader"]]


def test_an_item_gets_the_entities_with_a_similar_name_as_candidates(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: an entity `customer_account`, and a new file that says `CustomerAccounts`.
    Act: mark that name.
    Assert: the entity is a candidate of the item.
    """
    (folder / "new.md").write_text("CustomerAccounts are synced nightly.\n")
    atlas("list_inventory", location=str(folder))
    (new,) = atlas("list_ranges")["to_mark"]

    marked = atlas("mark", range=new, directives=["text=CustomerAccounts"])

    assert finished["customer_account"] in [candidate["id"] for candidate in marked["items"][0]["candidates"]]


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


@pytest.mark.parametrize(
    ("sent", "parsed"),
    [
        ("text=orders", (None, "orders", None, None)),
        ("text=has%20-,orders", ("has ", "orders", None, None)),
        ("text=The,table", (None, "The", "table", None)),
        ("text=Each%20-,customer,account,-%20has", ("Each ", "customer", "account", " has")),
        ("text=well%2Dknown,-%2C", (None, "well-known", None, ",")),
    ],
)
def test_a_directive_has_up_to_four_decoded_terms(
    sent: str, parsed: tuple[str | None, str, str | None, str | None]
) -> None:
    """
    Arrange: a text directive.
    Act: parse it.
    Assert: each term is percent-decoded and a term that is left out is None.
    """
    terms = Directive(sent).terms

    assert (terms.prefix, terms.start, terms.end, terms.suffix) == parsed


@pytest.mark.parametrize(
    ("directive", "quotes"),
    [
        ("text=customer", ["customer", "customer"]),
        ("text=Each%20-,customer", ["customer"]),
        ("text=customer,-_account", ["customer"]),
        ("text=The,table", ["The customer_account table"]),
        ("text=Each%20-,customer,account,-%20has", ["customer account"]),
        ("text=joins%20-,Sales,Header", ["SalesOrderHeader"]),
        ("text=invoice", []),
    ],
)
def test_a_directive_matches_each_place_that_its_terms_allow(directive: str, quotes: list[str]) -> None:
    """
    Arrange: a text and a directive.
    Act: find the places of the directive.
    Assert: the prefix and the suffix choose the place, and an end term makes the match run to it.
    """
    places = find_directive_places(TEXT, Directive(directive))

    assert [TEXT[place.start : place.stop] for place in places] == quotes


def test_a_place_counts_code_points() -> None:
    """
    Arrange: a text with a character outside the basic plane before the name.
    Act: find the name.
    Assert: the place counts that character as one.
    """
    places = find_directive_places("😀 orders", Directive("text=orders"))

    assert places == [TextPlace(start=2, stop=8)]
