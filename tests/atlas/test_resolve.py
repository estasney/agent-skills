import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import JsonValue
from rdflib import RDF, Literal, URIRef

from agent_skills_mcp.atlas.chunks import RangeDone, Stage
from agent_skills_mcp.atlas.committing import Undecided
from agent_skills_mcp.atlas.deciding import DecisionsRefused, MarkOpen, Repeated, UnknownItem
from agent_skills_mcp.atlas.decisions import Created, Decision, Match, Matched, New
from agent_skills_mcp.atlas.editing import Create, Update
from agent_skills_mcp.atlas.entities import BuiltIn, Duplicate, RemovedEntity
from agent_skills_mcp.atlas.export import build_web_annotation_namespace
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.leasing import Leased, NothingLeft
from agent_skills_mcp.atlas.marking import Item, MarkClosed
from agent_skills_mcp.atlas.records import Claim, StringValue, build_server_agent, build_worker_agent
from agent_skills_mcp.atlas.vocabulary import Start

from .reads import find_candidates, write_edits, write_merge
from .tools import Clock, build_environment_server, build_tools, open_store


def survey_files(tmp_path: Path, contents: dict[str, bytes]) -> tuple[Path, Path]:
    database = tmp_path / "atlas.sqlite3"
    location = tmp_path / "repo"
    for name, data in contents.items():
        (location / name).parent.mkdir(parents=True, exist_ok=True)
        (location / name).write_bytes(data)
    build_tools(database).list_inventory(str(location))
    return database, location


def mark_text(tmp_path: Path, text: str, directives: list[str]) -> tuple[Path, Leased, list[str]]:
    database, _ = survey_files(tmp_path, {"f.txt": text.encode()})
    leased = build_tools(database).lease_range()
    found = [each.id for each in build_tools(database).mark_range(leased.range, directives)]
    build_tools(database).commit_range(leased.range)
    return database, leased, found


def create_entity(database: Path, label: str, description: str) -> str:
    store = open_store(database)
    try:
        [entity] = write_edits(store, build_server_agent(), [Create(label=label, description=description)])
    finally:
        store.database.close()
    return entity


def build_match(item: str, entity: str) -> Matched:
    return Matched(match=Match(item=item, entity=entity))


def build_create(item: str, label: str, description: str) -> Created:
    return Created(create=New(item=item, label=label, description=description))


def list_refusal_types(refused: DecisionsRefused) -> dict[int, type[Exception]]:
    return {index: type(why) for index, why in refused.failures.items()}


def read_mentions(database: Path, entity: str) -> list[str]:
    with sqlite3.connect(database) as connection:
        found = connection.execute(
            "SELECT a.exact FROM entity_mention m JOIN annotation a ON a.id = m.annotation WHERE m.entity = ? "
            "ORDER BY a.start",
            (entity,),
        ).fetchall()
    connection.close()
    return [str(quote) for (quote,) in found]


def count_changes(database: Path, entity: str) -> int:
    with sqlite3.connect(database) as connection:
        (found,) = connection.execute("SELECT count(*) FROM change WHERE entity = ?", (entity,)).fetchone()
    connection.close()
    return int(found)


@pytest.mark.parametrize(
    ("text", "directives", "quotes"),
    [("cust_acct = CUST_ACCT\n", ["text=cust_acct", "text=CUST_ACCT"], ["CUST_ACCT", "cust_acct"])],
)
@pytest.mark.parametrize(("label", "description"), [("cust_acct", "table of customer accounts")])
@pytest.mark.parametrize("later", [10_000.0])
def test_a_range_whose_lease_ended_after_marking_is_leased_for_resolve(
    tmp_path: Path,
    clock: Clock,
    text: str,
    directives: list[str],
    quotes: list[str],
    label: str,
    description: str,
    later: float,
) -> None:
    """
    Arrange: a range whose mark stage is committed, an entity with the marked name, and the lease ended.
    Act: ask for a range.
    Assert: the same text comes back at stage resolve under a new R id, with its item, quotes and candidate.
    """
    database, first, [item] = mark_text(tmp_path, text, directives)
    entity = create_entity(database, label, description)
    clock.now += timedelta(seconds=later)

    result = build_tools(database, clock).lease_range()

    assert (result.stage, result.text, result.path) == (Stage.RESOLVE, first.text, first.path)
    assert result.range != first.range
    assert [(each.id, each.quotes) for each in result.items] == [(item, quotes)]
    assert entity in [candidate.id for candidate in result.items[0].candidates]


@pytest.mark.parametrize(("text", "first", "second"), [("ab\ncd\n", "text=ab", "text=cd")])
@pytest.mark.parametrize("limit", ["3"])
@pytest.mark.parametrize("later", [10_000.0])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_range_waiting_for_resolve_is_leased_before_new_marking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    text: str,
    first: str,
    second: str,
    limit: str,
    later: float,
    file: str,
) -> None:
    """
    Arrange: a file of two ranges. The first range's mark stage is committed and its lease ended.
    Act: ask for a range.
    Assert: the first range comes back at stage resolve, before the second range is marked.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database, clock).lease_range()
    build_tools(database, clock).mark_range(leased.range, [first])
    build_tools(database, clock).commit_range(leased.range)
    clock.now += timedelta(seconds=later)

    result = build_tools(database, clock).lease_range()

    assert (result.stage, result.text) == (Stage.RESOLVE, leased.text)


@pytest.mark.parametrize(("text", "directive"), [("alpha beta\n", "text=alpha")])
@pytest.mark.parametrize(("label", "description"), [("alpha", "the first letter")])
@pytest.mark.parametrize("file", ["f.txt"])
def test_resolve_before_the_mark_commit_is_refused(
    tmp_path: Path, text: str, directive: str, label: str, description: str, file: str
) -> None:
    """
    Arrange: a leased range with a mark, not committed.
    Act: resolve its item.
    Assert: the call is refused because the mark stage is open.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    [item] = build_tools(database).mark_range(leased.range, [directive])

    with pytest.raises(MarkOpen):
        build_tools(database).resolve_range(leased.range, [build_create(item.id, label, description)])


@pytest.mark.parametrize(
    ("text", "directives", "label", "expected"),
    [
        pytest.param(
            "cust_acct = CUST_ACCT\n",
            ["text=cust_acct", "text=CUST_ACCT"],
            "cust_acct",
            ["CUST_ACCT"],
            id="new-spelling-becomes-alias",
        ),
        pytest.param(
            "the customer\naccount\n",
            ["text=customer%0Aaccount"],
            "client",
            ["customer\naccount"],
            id="name-over-two-lines",
        ),
        pytest.param("ledger ledger\n", ["text=ledger,-%20", "text=%20-,ledger"], "ledger", [], id="label-not-alias"),
    ],
)
@pytest.mark.parametrize("description", ["a database table"])
def test_a_match_stores_the_mentions_and_new_spellings(
    tmp_path: Path, text: str, directives: list[str], label: str, expected: list[str], description: str
) -> None:
    """
    Arrange: a range at stage resolve with one item, and an entity whose label is one spelling of it.
    Act: match the item to the entity.
    Assert: each mention is stored on the entity, and each spelling other than the label becomes an alias.
    """
    database, leased, [item] = mark_text(tmp_path, text, directives)
    entity = create_entity(database, label, description)

    result = build_tools(database).resolve_range(leased.range, [build_match(item, entity)])

    assert [(each.item, each.entity) for each in result.decided] == [(item, entity)]
    assert len(read_mentions(database, entity)) == len(directives)
    assert build_tools(database).get_entities([entity])[0].aliases == expected


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "descriptions"), [("ledger", ["table of postings", "list of postings"])])
def test_a_match_on_a_merged_id_stores_on_the_kept_entity(
    tmp_path: Path, text: str, directive: str, label: str, descriptions: list[str]
) -> None:
    """
    Arrange: a range at stage resolve and two entities merged into the lower id.
    Act: match the item to the higher, merged id.
    Assert: the mention is stored on the kept entity, and the reply says which id was sent.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    kept, gone = (create_entity(database, label, each) for each in descriptions)
    store = open_store(database)
    write_merge(store, build_server_agent(), frozenset({kept, gone}))
    store.database.close()

    result = build_tools(database).resolve_range(leased.range, [build_match(item, gone)])

    assert [(each.entity, each.redirected_from) for each in result.decided] == [(kept, gone)]
    assert read_mentions(database, kept) == [directive.removeprefix("text=")]
    assert read_mentions(database, gone) == []


@pytest.mark.parametrize(("text", "directive"), [("a file\n", "text=file")])
@pytest.mark.parametrize("built_in", ["Q1", "Q2", "P1", "P4"])
def test_a_match_on_a_built_in_is_refused(tmp_path: Path, text: str, directive: str, built_in: str) -> None:
    """
    Arrange: a range at stage resolve.
    Act: match the item to a built-in class or property.
    Assert: the call is refused for that decision, and nothing is stored on the built-in.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])

    with pytest.raises(DecisionsRefused) as refused:
        build_tools(database).resolve_range(leased.range, [build_match(item, built_in)])

    assert list_refusal_types(refused.value) == {0: BuiltIn}
    assert read_mentions(database, built_in) == []


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "description", "sent"), [("ledger", "table of postings", "LEDGER")])
def test_a_create_like_an_existing_entity_is_refused_with_its_id(
    tmp_path: Path, text: str, directive: str, label: str, description: str, sent: str
) -> None:
    """
    Arrange: a range at stage resolve and an entity with a label and description.
    Act: create an entity for the item with the same label and description after normalization.
    Assert: the call is refused, and the error gives the existing entity's id.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    entity = create_entity(database, label, description)

    with pytest.raises(DecisionsRefused) as refused:
        build_tools(database).resolve_range(leased.range, [build_create(item, sent, description)])

    match refused.value.failures[0]:
        case Duplicate(entity=found):
            assert found == entity
        case other:
            pytest.fail(f"refused for {other!r}")


@pytest.mark.parametrize(
    ("text", "directives", "label", "aliases"),
    [
        pytest.param("orders and ORDERS\n", ["text=orders", "text=ORDERS"], "orders", ["ORDERS"], id="spelling-alias"),
        pytest.param("orders\n", ["text=orders"], "order table", ["orders"], id="quote-alias"),
    ],
)
@pytest.mark.parametrize("description", ["database table of orders"])
def test_a_create_stores_the_entity_with_its_mentions(
    tmp_path: Path, text: str, directives: list[str], label: str, aliases: list[str], description: str
) -> None:
    """
    Arrange: a range at stage resolve with one item.
    Act: create an entity for the item.
    Assert: the new entity has the label, the description, each quote other than the label as alias, and the
    mentions.
    """
    database, leased, [item] = mark_text(tmp_path, text, directives)

    [result] = build_tools(database).resolve_range(leased.range, [build_create(item, label, description)]).decided

    [found] = build_tools(database).get_entities([result.entity])
    assert (found.label, found.description, found.aliases) == (label, description, aliases)
    assert len(read_mentions(database, result.entity)) == len(directives)


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "first", "second"), [("ledger", "table of postings", "book of accounts")])
@pytest.mark.parametrize("changes", [(3, 2)])
def test_a_new_decision_is_a_revision(
    tmp_path: Path, text: str, directive: str, label: str, first: str, second: str, changes: tuple[int, int]
) -> None:
    """
    Arrange: a range at stage resolve whose item is matched to one entity.
    Act: match the item to another entity.
    Assert: the mention moves to the second entity, and the change log of each entity has a change for it.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    before, after = create_entity(database, label, first), create_entity(database, label, second)
    build_tools(database).resolve_range(leased.range, [build_match(item, before)])

    build_tools(database).resolve_range(leased.range, [build_match(item, after)])

    assert (read_mentions(database, before), read_mentions(database, after)) == ([], [directive.removeprefix("text=")])
    assert (count_changes(database, before), count_changes(database, after)) == changes


def create_aliased_entity(database: Path, label: str, description: str, aliases: list[str]) -> str:
    store = open_store(database)
    try:
        [entity] = write_edits(
            store, build_server_agent(), [Create(label=label, description=description, aliases=aliases)]
        )
    finally:
        store.database.close()
    return entity


def list_removed_aliases(database: Path, entity: str) -> list[str]:
    store = open_store(database)
    try:
        return [
            alias for each in store.log.list_changes() if each.entity == entity for alias in each.body.aliases_removed
        ]
    finally:
        store.database.close()


@pytest.mark.parametrize(("text", "directives"), [("cust_acct = CUST_ACCT\n", ["text=cust_acct", "text=CUST_ACCT"])])
@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(list[str](), ["CUST_ACCT", "cust_acct"], id="no-alias-before"),
        pytest.param(["client"], ["CUST_ACCT", "client", "cust_acct"], id="alias-before"),
    ],
)
@pytest.mark.parametrize(("label", "first", "second"), [("ledger", "table of postings", "book of accounts")])
@pytest.mark.parametrize("revision", ["match", "create"])
def test_a_revised_decision_moves_the_mentions_and_removes_no_alias(
    tmp_path: Path,
    text: str,
    directives: list[str],
    before: list[str],
    after: list[str],
    label: str,
    first: str,
    second: str,
    revision: str,
) -> None:
    """
    Arrange: a range at stage resolve whose item is matched to an entity, which gave it the item's spellings as
    aliases.
    Act: match the item to another entity, or create one for it.
    Assert: the mentions are on the entity of the new decision, which has the spellings. The first entity keeps every
    alias, and its change log has none removed.
    """
    database, leased, [item] = mark_text(tmp_path, text, directives)
    wrong = create_aliased_entity(database, label, first, before)
    build_tools(database).resolve_range(leased.range, [build_match(item, wrong)])
    decision = (
        build_match(item, create_entity(database, label, second))
        if revision == "match"
        else build_create(item, label, second)
    )

    [result] = build_tools(database).resolve_range(leased.range, [decision]).decided

    spellings = [each.removeprefix("text=") for each in directives]
    assert (read_mentions(database, wrong), read_mentions(database, result.entity)) == ([], spellings)
    assert build_tools(database).get_entities([wrong])[0].aliases == after
    assert list_removed_aliases(database, wrong) == []
    assert build_tools(database).get_entities([result.entity])[0].aliases == sorted(spellings)


@pytest.mark.parametrize(
    ("contents", "directives", "spelling"),
    [
        pytest.param(["acct a\n", "acct b\n"], ["text=acct", "text=acct"], "acct", id="same-spelling"),
        pytest.param(["acct a\n", "ledger b\n"], ["text=acct", "text=ledger"], "acct", id="other-spelling"),
    ],
)
@pytest.mark.parametrize(("label", "first", "second"), [("ledger", "table of postings", "book of accounts")])
def test_a_spelling_finds_both_entities_after_a_revision(
    tmp_path: Path, contents: list[str], directives: list[str], spelling: str, label: str, first: str, second: str
) -> None:
    """
    Arrange: two files that name a thing. A worker created an entity for the first file's item and matched the second
    file's item to it.
    Act: revise the first decision to a match on another entity.
    Assert: a search for the first file's spelling gives both entities, each with its description.
    """
    database, _ = survey_files(tmp_path, {f"f{index}.txt": each.encode() for index, each in enumerate(contents)})
    right = create_entity(database, label, second)
    ranges: list[tuple[str, str]] = []
    for directive in directives:
        leased = build_tools(database).lease_range()
        [item] = build_tools(database).mark_range(leased.range, [directive])
        build_tools(database).commit_range(leased.range)
        ranges.append((leased.range, item.id))
    [(held, moved), (other, kept)] = ranges
    [wrong] = build_tools(database).resolve_range(held, [build_create(moved, label, first)]).decided
    build_tools(database).resolve_range(other, [build_match(kept, wrong.entity)])

    build_tools(database).resolve_range(held, [build_match(moved, right)])

    assert [(each.id, each.description, each.match) for each in build_tools(database).search_entities(spelling)] == [
        (right, second, spelling),
        (wrong.entity, first, spelling),
    ]


@pytest.mark.parametrize(("text", "directive", "expected"), [("see acct\n", "text=acct", ["account", "acct"])])
@pytest.mark.parametrize(
    ("kept", "gone", "other"),
    [(("ledger", "table of postings"), ("account", "one posting"), ("journal", "book of accounts"))],
)
def test_a_decision_revised_after_a_merge_removes_no_alias(
    tmp_path: Path,
    text: str,
    directive: str,
    expected: list[str],
    kept: tuple[str, str],
    gone: tuple[str, str],
    other: tuple[str, str],
) -> None:
    """
    Arrange: an item matched to an entity that then was merged into another one.
    Act: match the item to a third entity.
    Assert: the kept entity still has the label of the merged one and the spelling as aliases.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    low, high, right = (create_entity(database, *each) for each in (kept, gone, other))
    build_tools(database).resolve_range(leased.range, [build_match(item, high)])
    store = open_store(database)
    write_merge(store, build_server_agent(), frozenset({low, high}))
    store.database.close()

    build_tools(database).resolve_range(leased.range, [build_match(item, right)])

    assert build_tools(database).get_entities([low])[0].aliases == expected


def find_ids(database: Path, name: str) -> tuple[list[str], list[str]]:
    return [each.id for each in find_candidates(database, name)], [
        each.id for each in build_tools(database).search_entities(name)
    ]


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "first", "second"), [("general ledger", "table of postings", "book of accounts")])
@pytest.mark.parametrize("name", ["general ledger", "ledgers", "gener"])
def test_a_created_entity_without_mentions_is_not_found(
    tmp_path: Path, text: str, directive: str, label: str, first: str, second: str, name: str
) -> None:
    """
    Arrange: an entity created for an item, and another entity with the same label.
    Act: revise the create to a match on the other entity.
    Assert: candidates and search give only the other entity, by same name, full text and trigram. The created entity
    keeps its label and description.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    right = create_entity(database, label, second)
    [left] = build_tools(database).resolve_range(leased.range, [build_create(item, label, first)]).decided

    build_tools(database).resolve_range(leased.range, [build_match(item, right)])

    assert find_ids(database, name) == ([right], [right])
    [kept] = build_tools(database).get_entities([left.entity])
    assert (kept.label, kept.description) == (label, first)


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "first", "second"), [("general ledger", "table of postings", "book of accounts")])
def test_a_created_entity_with_a_mention_again_is_found_again(
    tmp_path: Path, text: str, directive: str, label: str, first: str, second: str
) -> None:
    """
    Arrange: an entity created for an item, whose create was revised to a match on another entity.
    Act: match the item to the created entity.
    Assert: candidates and search give both entities.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    right = create_entity(database, label, second)
    [left] = build_tools(database).resolve_range(leased.range, [build_create(item, label, first)]).decided
    build_tools(database).resolve_range(leased.range, [build_match(item, right)])

    build_tools(database).resolve_range(leased.range, [build_match(item, left.entity)])

    assert find_ids(database, label) == ([right, left.entity], [right, left.entity])


@pytest.mark.parametrize(("name", "content"), [("db/orders.sql", b"select 1;\n")])
@pytest.mark.parametrize("sent", ["orders.sql", "db"])
def test_an_inventory_entity_without_mentions_is_found(tmp_path: Path, name: str, content: bytes, sent: str) -> None:
    """
    Arrange: a surveyed folder with a file in a folder, none of them mentioned.
    Act: look up the name of the file or the folder.
    Assert: the first candidate and the first search result have its path as label.
    """
    database, location = survey_files(tmp_path, {name: content})

    [candidate, *_], [hit, *_] = find_candidates(database, sent), build_tools(database).search_entities(sent)

    path = next(each for each in [location / name, (location / name).parent] if each.name == sent)
    assert (candidate.label, hit.label) == (str(path), str(path))


@pytest.mark.parametrize(
    ("text", "directive"),
    [
        pytest.param("two invoices\n", "text=invoices", id="plural"),
        pytest.param("for invoicing\n", "text=invoicing", id="ing"),
        pytest.param("was invoiced\n", "text=invoiced", id="ed"),
    ],
)
@pytest.mark.parametrize(("label", "description"), [("invoice", "a request to pay")])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_marked_word_form_has_the_base_word_as_candidate(
    tmp_path: Path, text: str, directive: str, label: str, description: str, file: str
) -> None:
    """
    Arrange: a leased range that has a plural, -ing or -ed form of a word, and an entity with the word as label.
    Act: mark the form.
    Assert: the entity is a candidate of the item.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    entity = create_entity(database, label, description)
    leased = build_tools(database).lease_range()

    [item] = build_tools(database).mark_range(leased.range, [directive])

    assert [each.id for each in item.candidates] == [entity]


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])
@pytest.mark.parametrize("times", [2, 3])
@pytest.mark.parametrize("changes", [2])
def test_the_same_decision_again_changes_nothing(
    tmp_path: Path, text: str, directive: str, label: str, description: str, times: int, changes: int
) -> None:
    """
    Arrange: a range at stage resolve and an entity.
    Act: match the item to the entity in several calls.
    Assert: the entity's change log has one change for the match.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    entity = create_entity(database, label, description)

    for _ in range(times):
        build_tools(database).resolve_range(leased.range, [build_match(item, entity)])

    assert count_changes(database, entity) == changes


@pytest.mark.parametrize(("text", "directives"), [("alpha beta\n", ["text=alpha", "text=beta"])])
@pytest.mark.parametrize(("label", "description"), [("alpha", "the first letter")])
def test_commit_is_refused_while_an_item_is_undecided(
    tmp_path: Path, text: str, directives: list[str], label: str, description: str
) -> None:
    """
    Arrange: a range at stage resolve with two items, one decided.
    Act: commit the range.
    Assert: the commit is refused and names the undecided item.
    """
    database, leased, [first, second] = mark_text(tmp_path, text, directives)
    build_tools(database).resolve_range(leased.range, [build_create(first, label, description)])

    with pytest.raises(Undecided) as refused:
        build_tools(database).commit_range(leased.range)

    assert refused.value.undecided == [second]


@pytest.mark.parametrize(("text", "directives"), [("alpha beta\n", ["text=alpha", "text=beta"]), ("blank\n", [])])
@pytest.mark.parametrize("description", ["a word in the test text"])
def test_commit_after_every_decision_finishes_the_range(
    tmp_path: Path, text: str, directives: list[str], description: str
) -> None:
    """
    Arrange: a range at stage resolve whose every item has a decision.
    Act: commit the range.
    Assert: the range is done, and status counts it as done.
    """
    database, leased, found = mark_text(tmp_path, text, directives)
    build_tools(database).resolve_range(
        leased.range,
        [
            build_create(item, directive.removeprefix("text="), description)
            for item, directive in zip(found, directives, strict=True)
        ],
    )

    result = build_tools(database).commit_range(leased.range)

    assert result.stage == Stage.DONE
    assert build_tools(database).count_ranges().done == 1


@pytest.mark.parametrize(("text", "directive"), [("alpha beta\n", "text=alpha")])
@pytest.mark.parametrize("call", ["mark", "resolve", "commit"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_done_range_takes_no_more_calls(tmp_path: Path, text: str, directive: str, call: str, file: str) -> None:
    """
    Arrange: a range whose mark and resolve stages are committed.
    Act: mark, resolve or commit it again.
    Assert: the call is refused.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    build_tools(database).commit_range(leased.range)
    build_tools(database).commit_range(leased.range)

    with pytest.raises((MarkClosed, RangeDone)):
        match call:
            case "mark":
                build_tools(database).mark_range(leased.range, [directive])
            case "resolve":
                build_tools(database).resolve_range(leased.range, [])
            case _:
                build_tools(database).commit_range(leased.range)


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])
@pytest.mark.parametrize("later", [10_000.0])
def test_a_lease_that_ends_before_commit_keeps_its_work_and_the_next_worker_decides_again(
    tmp_path: Path, clock: Clock, text: str, directive: str, label: str, description: str, later: float
) -> None:
    """
    Arrange: a range at stage resolve whose item got an entity, and the lease ended before the commit.
    Act: lease the range again and commit it without a decision.
    Assert: the entity and its mention are kept, and the commit is refused until the new lease decides the item.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    [kept] = build_tools(database, clock).resolve_range(leased.range, [build_create(item, label, description)]).decided
    clock.now += timedelta(seconds=later)
    again = build_tools(database, clock).lease_range()

    with pytest.raises(Undecided):
        build_tools(database, clock).commit_range(again.range)

    assert [each.id for each in again.items] == [item]
    assert read_mentions(database, kept.entity) == [directive.removeprefix("text=")]


@pytest.mark.parametrize(("text", "directives"), [("alpha beta\n", ["text=alpha", "text=beta"])])
@pytest.mark.parametrize(("label", "description"), [("alpha", "the first letter")])
@pytest.mark.parametrize(("unknown", "error"), [("M99", UnknownItem), ("Q99", UnknownEntity)])
@pytest.mark.parametrize("built_in", ["Q1"])
def test_one_bad_decision_refuses_the_whole_call(
    tmp_path: Path,
    text: str,
    directives: list[str],
    label: str,
    description: str,
    unknown: str,
    error: type[Exception],
    built_in: str,
) -> None:
    """
    Arrange: a range at stage resolve with two items.
    Act: resolve with one good decision and one with an unknown item or entity.
    Assert: the call is refused for the bad decision only, and the good decision stores nothing.
    """
    database, leased, [first, second] = mark_text(tmp_path, text, directives)
    bad = build_match(unknown, built_in) if unknown.startswith("M") else build_match(second, unknown)

    with pytest.raises(DecisionsRefused) as refused:
        build_tools(database).resolve_range(leased.range, [build_create(first, label, description), bad])

    assert list_refusal_types(refused.value) == {1: error}
    assert find_labelled(database, label) == []


@pytest.mark.parametrize(("text", "directive"), [("alpha beta\n", "text=alpha")])
@pytest.mark.parametrize(("label", "description"), [("alpha", "the first letter")])
@pytest.mark.parametrize("built_in", ["Q1"])
def test_two_decisions_on_one_item_in_a_call_are_refused(
    tmp_path: Path, text: str, directive: str, label: str, description: str, built_in: str
) -> None:
    """
    Arrange: a range at stage resolve with one item.
    Act: send two decisions for the item in one call.
    Assert: both decisions are refused.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])

    with pytest.raises(DecisionsRefused) as refused:
        build_tools(database).resolve_range(
            leased.range, [build_create(item, label, description), build_match(item, built_in)]
        )

    assert list_refusal_types(refused.value) == {0: Repeated, 1: Repeated}


@pytest.mark.parametrize(("text", "directive"), [("see the ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "description", "start", "end"), [("ledger", "table of postings", 8, 14)])
def test_the_export_has_each_mention_as_a_web_annotation(
    tmp_path: Path, text: str, directive: str, label: str, description: str, start: int, end: int
) -> None:
    """
    Arrange: a range at stage resolve whose item got a new entity.
    Act: export the store.
    Assert: the mention is an annotation with the entity as body, the file as source, and position and quote
    selectors.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    [kept] = build_tools(database).resolve_range(leased.range, [build_create(item, label, description)]).decided
    store = open_store(database)

    graph = store.exporter.build_graph()

    base = store.settings.require_setting("base")
    store.database.close()
    oa = build_web_annotation_namespace()
    [annotation] = graph.subjects(oa.hasBody, URIRef(f"{base}{kept.entity}"))
    [target] = graph.objects(annotation, oa.hasTarget)
    selectors = {graph.value(each, RDF.type): each for each in graph.objects(target, oa.hasSelector)}
    position, quoted = selectors[oa.TextPositionSelector], selectors[oa.TextQuoteSelector]
    assert (annotation, RDF.type, oa.Annotation) in graph
    assert str(graph.value(target, oa.hasSource)).startswith(base)
    assert (str(graph.value(position, oa.start)), str(graph.value(position, oa.end))) == (str(start), str(end))
    assert graph.value(quoted, oa.exact) == Literal(directive.removeprefix("text="))


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "descriptions"), [("ledger", ["table of postings", "list of postings"])])
def test_a_merge_moves_the_mentions_to_the_kept_entity(
    tmp_path: Path, text: str, directive: str, label: str, descriptions: list[str]
) -> None:
    """
    Arrange: a range whose item is matched to the higher of two entities.
    Act: merge the two entities.
    Assert: the mention is on the kept, lower entity.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    kept, gone = (create_entity(database, label, each) for each in descriptions)
    build_tools(database).resolve_range(leased.range, [build_match(item, gone)])
    store = open_store(database)

    write_merge(store, build_server_agent(), frozenset({kept, gone}))

    store.database.close()
    assert (read_mentions(database, kept), read_mentions(database, gone)) == ([directive.removeprefix("text=")], [])


def build_decisions(found: list[Item], description: str, existing: dict[str, str]) -> list[Decision]:
    return [
        build_match(each.id, existing[each.quotes[0]])
        if each.quotes[0] in existing
        else build_create(each.id, each.quotes[0], description)
        for each in found
    ]


def list_duplicates(refused: DecisionsRefused) -> dict[int, str]:
    entities: dict[int, str] = {}
    for index, why in refused.failures.items():
        match why:
            case Duplicate(entity=entity):
                entities[index] = entity
            case _:
                pass
    return entities


def run_worker(database: Path, names: list[str], description: str) -> list[str]:
    done: list[str] = []
    while True:
        try:
            leased = build_tools(database).lease_range()
        except NothingLeft:
            return done
        found = leased.items
        if leased.stage == Stage.MARK:
            found = build_tools(database).mark_range(leased.range, [f"text={name}" for name in names])
            build_tools(database).commit_range(leased.range)
        existing: dict[str, str] = {}
        while True:
            sent = build_decisions(found, description, existing)
            try:
                build_tools(database).resolve_range(leased.range, sent)
                break
            except DecisionsRefused as refused:
                existing |= {found[index].quotes[0]: entity for index, entity in list_duplicates(refused).items()}
        build_tools(database).commit_range(leased.range)
        done.append(leased.text)


@pytest.mark.parametrize(("files", "lines", "workers"), [(4, 5, 4), (8, 2, 8)])
@pytest.mark.parametrize(("names", "description"), [(["orders", "ledger"], "a table the test text names")])
def test_parallel_workers_resolve_each_name_to_one_entity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    files: int,
    lines: int,
    workers: int,
    names: list[str],
    description: str,
) -> None:
    """
    Arrange: several files whose every line names the same things, one line per range.
    Act: run workers in parallel. Each leases, marks, commits, resolves and commits until nothing is left. Each matches
    the entity that a refused create names.
    Assert: every range is done once, each name is one entity, and that entity holds every mention of the name.
    """
    line = " ".join(names) + "\n"
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", str(len(line)))
    database, _ = survey_files(tmp_path, {f"f{file}.txt": (line * lines).encode() for file in range(files)})
    total = build_tools(database).count_ranges().not_leased

    with ThreadPoolExecutor(max_workers=workers) as pool:
        result = [
            text
            for done in pool.map(run_worker, [database] * workers, [names] * workers, [description] * workers)
            for text in done
        ]

    labelled = {name: find_labelled(database, name) for name in names}
    assert len(result) == total
    assert build_tools(database).count_ranges().done == total
    assert all(len(found) == 1 for found in labelled.values())
    assert {name: len(read_mentions(database, found[0])) for name, found in labelled.items()} == dict.fromkeys(
        names, total
    )


def find_labelled(database: Path, label: str) -> list[str]:
    with sqlite3.connect(database) as connection:
        found = connection.execute("SELECT entity FROM label WHERE label = ?", (label,)).fetchall()
    connection.close()
    return [str(entity) for (entity,) in found]


async def resolve_with_tools(directive: str, decisions: list[JsonValue]) -> tuple[JsonValue, str]:
    async with Client(build_environment_server()) as client:
        leased = await client.call_tool("lease_range", {})
        match leased.structured_content:
            case {"range": str(bound)}:
                pass
            case other:
                pytest.fail(f"unexpected reply {other}")
        await client.call_tool("mark", {"range": bound, "directives": [directive]})
        await client.call_tool("commit", {"range": bound})
        first = await client.call_tool("resolve", {"range": bound, "decisions": decisions})
        try:
            await client.call_tool("resolve", {"range": bound, "decisions": decisions})
        except ToolError as refused:
            return first.structured_content, str(refused)
        return first.structured_content, ""


@pytest.mark.parametrize(
    ("text", "directive", "item", "label", "description"),
    [("see ledger\n", "text=ledger", "M1", "ledger", "table of postings")],
)
@pytest.mark.parametrize("file", ["f.txt"])
def test_resolve_replies_through_the_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    directive: str,
    item: str,
    label: str,
    description: str,
    file: str,
) -> None:
    """
    Arrange: a surveyed file and the database setting.
    Act: lease, mark, commit and resolve through the MCP server with a create, then send the same create again.
    Assert: the first reply gives the new entity. The second is refused in plain language and names that entity.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    decisions: list[JsonValue] = [{"create": {"item": item, "label": label, "description": description}}]

    first, refused = asyncio.run(resolve_with_tools(directive, decisions))

    match first:
        case {"decided": [{"item": str(decided), "entity": str(entity)}]}:
            assert decided == item
            assert "decisions[0] is" in refused
            assert f"{entity} already has this label and description" in refused
            assert f'"entity":"{entity}"' in refused
        case _:
            pytest.fail(f"unexpected reply {first}")


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])
@pytest.mark.parametrize("later", [10_000.0])
@pytest.mark.parametrize("expected", [[(1, 0, 0), (0, 1, 0), (0, 0, 1)]])
def test_status_counts_the_resolve_stage(
    tmp_path: Path,
    clock: Clock,
    text: str,
    directive: str,
    label: str,
    description: str,
    later: float,
    expected: list[tuple[int, int, int]],
) -> None:
    """
    Arrange: a range whose mark stage is committed and whose lease ended.
    Act: read the status, lease the range for resolve and read it, then resolve, commit and read it.
    Assert: the range counts as waiting for resolve, then held, then done.
    """
    database, _, _ = mark_text(tmp_path, text, [directive])
    clock.now += timedelta(seconds=later)

    waiting = build_tools(database, clock).count_ranges()
    leased = build_tools(database, clock).lease_range()
    holding = build_tools(database, clock).count_ranges()
    build_tools(database, clock).resolve_range(leased.range, [build_create(leased.items[0].id, label, description)])
    build_tools(database, clock).commit_range(leased.range)
    done = build_tools(database, clock).count_ranges()

    assert [(each.waiting_for_resolve, each.held, each.done) for each in (waiting, holding, done)] == expected


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("path", "material"), [("ledger", "file:///ledger.md")])
def test_a_match_on_a_removed_entity_is_refused(
    tmp_path: Path, text: str, directive: str, path: str, material: str
) -> None:
    """
    Arrange: a range at stage resolve and an entity with no label, whose one statement was removed.
    Act: match the item to the removed entity.
    Assert: the call is refused for that decision, and nothing is stored on the entity.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    store = open_store(database)
    references = frozenset({store.ids.ensure_reference(build_server_agent(), material)})
    stated = Claim(property=Start.PATH, value=StringValue(value=path), references=references)
    [entity] = write_edits(store, build_server_agent(), [Create(claims=[stated])])
    [statement] = store.statements.list_statements(entity)
    write_edits(store, build_server_agent(), [Update(entity=entity, remove=[statement.id])])
    store.database.close()

    with pytest.raises(DecisionsRefused) as refused:
        build_tools(database).resolve_range(leased.range, [build_match(item, entity)])

    assert list_refusal_types(refused.value) == {0: RemovedEntity}
    assert (read_mentions(database, entity), build_tools(database).get_entities([entity])[0].aliases) == ([], [])


def read_agents(database: Path, entity: str) -> list[str]:
    with sqlite3.connect(database) as connection:
        found = connection.execute("SELECT agent FROM change WHERE entity = ? ORDER BY seq", (entity,)).fetchall()
    connection.close()
    return [str(agent) for (agent,) in found]


@pytest.mark.parametrize(("text", "directive"), [("see ledger\n", "text=ledger")])
@pytest.mark.parametrize(("label", "descriptions"), [("ledger", ["table of postings", "list of postings"])])
def test_decisions_are_recorded_under_the_worker(
    tmp_path: Path, text: str, directive: str, label: str, descriptions: list[str]
) -> None:
    """
    Arrange: a range at stage resolve and an entity the server wrote.
    Act: create an entity for the item, then match the item to the other entity.
    Assert: each change the decisions made is recorded under the worker's agent, not the server's.
    """
    database, leased, [item] = mark_text(tmp_path, text, [directive])
    other = create_entity(database, label, descriptions[1])
    [first] = build_tools(database).resolve_range(leased.range, [build_create(item, label, descriptions[0])]).decided

    build_tools(database).resolve_range(leased.range, [build_match(item, other)])

    worker = build_worker_agent().model_dump_json()
    assert read_agents(database, first.entity) == [worker, worker]
    assert read_agents(database, other)[1:] == [worker]
