from datetime import timedelta
from pathlib import Path

import pytest
import time_machine
from fastmcp.exceptions import ToolError

from agent_skills_mcp.atlas.directives import Directive, TextPlace, find_directive_places
from tests.atlas.conftest import TEXT, Atlas


def test_a_lease_gives_the_text_of_a_range(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a surveyed folder with one text file.
    Act: lease a range.
    Assert: the reply has the R id, the mark stage, the path, the first line and the text.
    """
    atlas("list_inventory", location=str(folder))

    leased = atlas("lease_range")

    assert leased == {
        "range": "R1",
        "stage": "mark",
        "path": str(folder / "docs" / "orders.md"),
        "line": 1,
        "text": TEXT,
        "items": [],
    }


def test_a_held_range_is_not_leased_again(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a folder whose one range is held.
    Act: lease a range.
    Assert: nothing is left, and the count names the held range.
    """
    again = atlas("lease_range")

    assert again == {"nothing_left": True}
    assert atlas("count_ranges") == {"to_mark": 0, "to_resolve": 0, "held": 1, "done": 0}


def test_a_lease_that_ended_writes_nothing_and_frees_the_range(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a lease, and then more time than the lease lasts.
    Act: mark a name, then lease a range.
    Assert: the mark says that the lease ended, and the same range is leased again with no item.
    """
    with time_machine.travel(timedelta(hours=1), tick=False):
        marked = atlas("mark", range=leased, directives=["text=customer_account"])
        again = atlas("lease_range")

    assert marked == {"lease_ended": True}
    assert (again["range"], again["items"]) == (leased, [])


def test_each_call_on_a_range_renews_its_lease(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a lease of 600 seconds, and a mark after 400 seconds.
    Act: commit after 800 seconds.
    Assert: the commit is accepted.
    """
    with time_machine.travel(timedelta(seconds=400), tick=False):
        atlas("mark", range=leased, directives=["text=customer_account"])
    with time_machine.travel(timedelta(seconds=800), tick=False):
        committed = atlas("commit", range=leased)

    assert committed == {"range": leased, "stage": "resolve"}


def test_a_mark_gives_one_item_per_name(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a leased range with `Orders` and `orders` in its text.
    Act: mark both places.
    Assert: the reply has one item with both quotes.
    """
    marked = atlas("mark", range=leased, directives=["text=Orders", "text=has%20-,orders"])

    assert [(item["id"], item["quotes"]) for item in marked["items"]] == [("M1", ["Orders", "orders"])]


def test_a_mark_names_each_directive_that_does_not_match_one_place(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a leased range where `customer` is in two places and `invoice` is in none.
    Act: mark both and one name that matches one place.
    Assert: the one name is marked and the reply counts the places of the others.
    """
    marked = atlas("mark", range=leased, directives=["text=customer", "text=invoice", "text=SalesOrderHeader"])

    assert [item["quotes"] for item in marked["items"]] == [["SalesOrderHeader"]]
    assert marked["unmatched"] == [
        {"directive": "text=customer", "places": 2},
        {"directive": "text=invoice", "places": 0},
    ]


def test_a_second_mark_of_one_place_changes_nothing(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a leased range with one marked name.
    Act: mark the same place again and finish the range.
    Assert: the item is the same and the entity has one mention.
    """
    first = atlas("mark", range=leased, directives=["text=SalesOrderHeader"])

    second = atlas("mark", range=leased, directives=["text=SalesOrderHeader"])

    assert second == first
    atlas("commit", range=leased)
    resolved = atlas("resolve", range=leased, decisions=[{"item": "M1", "label": "header", "description": "a table"}])
    assert len(atlas("get_mentions", entities=[resolved["decided"][0]["entity"]])["result"]) == 1


@pytest.mark.parametrize(
    "directive", ["customer_account", "text=", "text=a,b,c,d,e", "text=well-known", "text=%20name"]
)
def test_a_directive_of_another_form_is_refused(atlas: Atlas, leased: str, directive: str) -> None:
    """
    Arrange: a leased range.
    Act: mark with a directive that is not in the form, or whose text begins with white space.
    Assert: the call fails at that directive.
    """
    with pytest.raises(ToolError, match=r"directives\.0"):
        atlas("mark", range=leased, directives=[directive])


def test_the_resolve_stage_takes_no_marks(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a range whose mark stage is committed.
    Act: mark a name.
    Assert: the call fails and names the stage.
    """
    atlas("commit", range=leased)

    with pytest.raises(ToolError, match="stage resolve"):
        atlas("mark", range=leased, directives=["text=SalesOrderHeader"])


def test_a_commit_waits_for_every_decision(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a range at the resolve stage with two items, one of them decided.
    Act: commit.
    Assert: the reply names the undecided item and the range stays at the resolve stage.
    """
    atlas("mark", range=leased, directives=["text=SalesOrderHeader", "text=customer_account"])
    atlas("commit", range=leased)
    resolved = atlas("resolve", range=leased, decisions=[{"item": "M1", "label": "header", "description": "a table"}])

    committed = atlas("commit", range=leased)

    assert resolved["undecided"] == ["M2"]
    assert committed == {"undecided": ["M2"]}
    assert atlas("count_ranges") == {"to_mark": 0, "to_resolve": 0, "held": 1, "done": 0}


def test_a_finished_range_is_done(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a range with every item decided and both stages committed.
    Act: count the ranges and lease one.
    Assert: the range is done and nothing is left.
    """
    assert atlas("count_ranges") == {"to_mark": 0, "to_resolve": 0, "held": 0, "done": 1}
    assert atlas("lease_range") == {"nothing_left": True}


def test_a_create_with_the_label_and_description_of_an_entity_matches_it(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a range at the resolve stage with two items.
    Act: create an entity for one item, then send the same create for both.
    Assert: both items are the first entity.
    """
    atlas("mark", range=leased, directives=["text=customer_account", "text=customer%20account"])
    atlas("commit", range=leased)
    first = atlas("resolve", range=leased, decisions=[{"item": "M1", "label": "account", "description": "a buyer"}])

    both = atlas(
        "resolve",
        range=leased,
        decisions=[{"item": item, "label": "account", "description": "a buyer"} for item in ("M1", "M2")],
    )

    entity = first["decided"][0]["entity"]
    assert both == {"decided": [{"item": "M1", "entity": entity}, {"item": "M2", "entity": entity}], "undecided": []}


def test_a_decision_on_an_unknown_item_or_entity_fails_and_writes_nothing(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a range at the resolve stage with one item.
    Act: decide the item and an item that is not there, then match an entity that is not there.
    Assert: both calls fail and the item is still undecided.
    """
    atlas("mark", range=leased, directives=["text=SalesOrderHeader"])
    atlas("commit", range=leased)
    create = {"item": "M1", "label": "header", "description": "a table"}

    with pytest.raises(ToolError, match="No row was found"):
        atlas("resolve", range=leased, decisions=[create, {**create, "item": "M9"}])
    with pytest.raises(ToolError, match="No row was found"):
        atlas("resolve", range=leased, decisions=[{"item": "M1", "entity": "Q99"}])

    assert atlas("search_entities", search="header")["result"] == []


def test_a_range_that_waits_for_resolve_is_leased_first(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: two files, the range of the second one at the resolve stage with a lease that ended.
    Act: lease a range.
    Assert: the reply is the range at the resolve stage with its undecided item.
    """
    (folder / "a.md").write_text("About invoices.\n")
    atlas("list_inventory", location=str(folder))
    with time_machine.travel(timedelta(hours=-1), tick=False):
        first, second = atlas("lease_range"), atlas("lease_range")
        atlas("mark", range=second["range"], directives=["text=SalesOrderHeader"])
        atlas("commit", range=second["range"])

    leased = atlas("lease_range")

    assert (first["path"], leased["range"], leased["stage"]) == (str(folder / "a.md"), second["range"], "resolve")
    assert [item["quotes"] for item in leased["items"]] == [["SalesOrderHeader"]]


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
    leased = atlas("lease_range")["range"]

    marked = atlas("mark", range=leased, directives=["text=CustomerAccounts"])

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


def test_a_revise_of_an_unfinished_item_fails(atlas: Atlas, leased: str) -> None:
    """
    Arrange: a range at the resolve stage with one item.
    Act: revise the item.
    Assert: the call fails.
    """
    atlas("mark", range=leased, directives=["text=SalesOrderHeader"])
    atlas("commit", range=leased)

    with pytest.raises(ToolError, match="No row was found"):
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
