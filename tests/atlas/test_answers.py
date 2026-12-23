import asyncio
import sqlite3
from itertools import permutations
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.decisions import Created, Match, Matched, New
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.leasing import Leased, NothingLeft
from agent_skills_mcp.atlas.lookup import NoLine
from agent_skills_mcp.atlas.records import build_server_agent
from tests.replies import join_text

from .reads import write_edits, write_merge
from .tools import build_environment_server, build_tools, open_store


def create_database(folder: Path) -> Path:
    database = folder / "atlas.sqlite3"
    open_store(database, base="urn:test:").database.close()
    return database


def create_entity(database: Path, label: str, description: str, aliases: list[str]) -> str:
    store = open_store(database)
    try:
        [entity] = write_edits(
            store, build_server_agent(), [Create(label=label, description=description, aliases=aliases)]
        )
    finally:
        store.database.close()
    return entity


def merge_entities(database: Path, kept: str, gone: str) -> None:
    store = open_store(database)
    try:
        write_merge(store, build_server_agent(), frozenset({kept, gone}))
    finally:
        store.database.close()


def survey_files(tmp_path: Path, contents: dict[str, str]) -> tuple[Path, Path]:
    database = tmp_path / "atlas.sqlite3"
    location = tmp_path / "repo"
    for name, data in contents.items():
        (location / name).parent.mkdir(parents=True, exist_ok=True)
        (location / name).write_text(data, encoding="utf-8")
    build_tools(database).list_inventory(str(location))
    return database, location


def lease_every_range(database: Path) -> list[Leased]:
    found: list[Leased] = []
    while True:
        try:
            found.append(build_tools(database).lease_range())
        except NothingLeft:
            return found


def resolve_every_range(database: Path, directives: list[str], label: str | None, description: str) -> None:
    for leased in lease_every_range(database):
        found = build_tools(database).mark_range(
            leased.range, [each for each in directives if each.split("=")[1] in leased.text]
        )
        build_tools(database).commit_range(leased.range)
        decisions: list[Matched | Created] = []
        for item in found:
            name = label or item.quotes[0]
            match [each.id for each in item.candidates if each.label == name]:
                case [entity]:
                    decisions.append(Matched(match=Match(item=item.id, entity=entity)))
                case _:
                    decisions.append(Created(create=New(item=item.id, label=name, description=description)))
        build_tools(database).resolve_range(leased.range, decisions)
        build_tools(database).commit_range(leased.range)


def call_tool(name: str, arguments: dict[str, JsonValue]) -> tuple[bool, JsonValue, str]:
    async def run() -> tuple[bool, JsonValue, str]:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool(name, arguments, raise_on_error=False)
            said = join_text(result.content)
            return result.is_error, (result.structured_content or {}).get("result"), said

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("entities", "sent", "expected"),
    [
        pytest.param(
            [
                ("account", "table of customer accounts", list[str]()),
                ("account", "login account of a user", list[str]()),
                ("customer account", "a person who buys", list[str]()),
            ],
            "account",
            [
                {"id": "Q3", "label": "account", "description": "table of customer accounts", "match": "account"},
                {"id": "Q4", "label": "account", "description": "login account of a user", "match": "account"},
            ],
            id="shared-label",
        ),
        pytest.param(
            [("ledger", "database table of postings", ["ledger_tbl"])],
            "LEDGER_TBL",
            [{"id": "Q3", "label": "ledger", "description": "database table of postings", "match": "ledger_tbl"}],
            id="alias-after-normalization",
        ),
        pytest.param(
            [("Account", "table of customer accounts", list[str]())],
            "  account\t",
            [{"id": "Q3", "label": "Account", "description": "table of customer accounts", "match": "Account"}],
            id="white-space-and-case",
        ),
        pytest.param(
            [("Customer\nAccount", "table of customer accounts", list[str]())],
            "customer account\n",
            [
                {
                    "id": "Q3",
                    "label": "Customer\nAccount",
                    "description": "table of customer accounts",
                    "match": "Customer\nAccount",
                }
            ],
            id="line-breaks",
        ),
    ],
)
def test_search_returns_every_exact_match_and_nothing_else(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entities: list[tuple[str, str, list[str]]],
    sent: str,
    expected: list[dict[str, str]],
) -> None:
    """
    Arrange: entities, some of which share a label or alias with the search after name normalization.
    Act: call search_entities on the server.
    Assert: the reply lists every exact match. Each one has its id, label, description and the name that matched. No
    entity that matches only by full text is in the list.
    """
    database = create_database(tmp_path)
    for each in entities:
        create_entity(database, *each)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("search_entities", {"search": sent})

    assert not failed
    assert result == expected


@pytest.mark.parametrize(
    ("entities", "sent", "expected"),
    [
        pytest.param(
            [("customer account", "a person who buys", list[str]()), ("ledger", "table of postings", list[str]())],
            "account",
            [("Q3", "customer account")],
            id="full-text",
        ),
        pytest.param(
            [("ledger", "table of postings", list[str]())],
            "ledg",
            [("Q3", "ledger")],
            id="trigram",
        ),
        pytest.param(
            [("customer_account", "table of customer accounts", list[str]())],
            "customerAccount",
            [("Q3", "customer_account")],
            id="split-words",
        ),
        *(
            pytest.param(
                [(label, "a business term", list[str]()), ("ledger", "table of postings", list[str]())],
                sent,
                [("Q3", label)],
                id=f"{sent}-finds-{label}",
            )
            for sent, label in [
                ("invoices", "invoice"),
                ("invoice", "invoices"),
                ("companies", "company"),
                ("invoicing", "invoice"),
                ("shipped", "shipping"),
                ("customerInvoices", "invoice"),
            ]
        ),
    ],
)
def test_search_falls_back_when_nothing_matches_exactly(
    tmp_path: Path, entities: list[tuple[str, str, list[str]]], sent: str, expected: list[tuple[str, str]]
) -> None:
    """
    Arrange: entities none of whose labels or aliases equal the search after name normalization.
    Act: search.
    Assert: the fallback finds the entity and match names the label or alias that was found.
    """
    database = create_database(tmp_path)
    for each in entities:
        create_entity(database, *each)

    result = build_tools(database).search_entities(sent)

    assert [(each.id, each.match) for each in result] == expected


@pytest.mark.parametrize("sent", ["file", "directory", "instance of", "path"])
def test_search_leaves_out_built_in_classes_and_properties(tmp_path: Path, sent: str) -> None:
    """
    Arrange: a new database, which holds only the built-in classes and properties.
    Act: search for the label of one of them.
    Assert: nothing is found.
    """
    database = create_database(tmp_path)

    result = build_tools(database).search_entities(sent)

    assert result == []


@pytest.mark.parametrize(("label", "description", "count", "limit"), [("account", "table number", 4, 2)])
def test_search_gives_every_exact_match_past_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str, description: str, count: int, limit: int
) -> None:
    """
    Arrange: more entities with one label than the limit.
    Act: search for the label with the limit.
    Assert: every entity with the label comes back, lowest id first.
    """
    database = create_database(tmp_path)
    ids = [create_entity(database, label, f"{description} {index}", []) for index in range(count)]
    monkeypatch.setenv("DATA_ATLAS_CANDIDATE_LIMIT", str(limit))

    result = build_tools(database).search_entities(label)

    assert [each.id for each in result] == ids


@pytest.mark.parametrize(
    ("label", "description", "count", "sent", "limit"), [("customer account", "table number", 4, "account", 2)]
)
def test_search_fallback_is_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str, description: str, count: int, sent: str, limit: int
) -> None:
    """
    Arrange: more entities than the limit whose label contains the search as a word but does not equal it.
    Act: search with the limit.
    Assert: as many entities as the limit come back.
    """
    database = create_database(tmp_path)
    for index in range(count):
        create_entity(database, label, f"{description} {index}", [])
    monkeypatch.setenv("DATA_ATLAS_CANDIDATE_LIMIT", str(limit))

    result = build_tools(database).search_entities(sent)

    assert len(result) == limit


@pytest.mark.parametrize(("sent", "said"), [(" ", "- search is"), ("\n", "- search is")])
def test_search_of_blank_plain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sent: str, said: str) -> None:
    """
    Arrange: a database that DATA_ATLAS_DATABASE names.
    Act: call search_entities with white space only.
    Assert: the call fails with a plain-language line that names the search argument.
    """
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(create_database(tmp_path)))

    failed, _, message = call_tool("search_entities", {"search": sent})

    assert failed
    assert said in message


@pytest.mark.parametrize(
    ("contents", "directives", "limit", "label", "description", "expected"),
    [
        pytest.param(
            {"db/orders.sql": "-- orders\nselect cust_acct\nfrom t;\n\njoin CUST_ACCT\n"},
            ["text=cust_acct", "text=CUST_ACCT"],
            "20",
            "customer account",
            "table of customer accounts",
            [("M1", "db/orders.sql", 2, "cust_acct"), ("M2", "db/orders.sql", 5, "CUST_ACCT")],
            id="lines-across-ranges",
        ),
        pytest.param(
            {"docs/login.md": "# Login\n\nan account\n"},
            ["text=account"],
            "1000",
            "account",
            "login account of a user",
            [("M1", "docs/login.md", 3, "account")],
            id="one-range",
        ),
    ],
)
def test_get_mentions_gives_item_absolute_file_line_and_quote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    contents: dict[str, str],
    directives: list[str],
    limit: str,
    label: str,
    description: str,
    expected: list[tuple[str, str, int, str]],
) -> None:
    """
    Arrange: a surveyed file whose ranges are marked and resolved to one entity, with ranges smaller than the file.
    Act: call get_mentions on the server for the entity.
    Assert: each mention is one row. It has the entity, the item, the absolute path, the line in the file and the
    exact quote.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, location = survey_files(tmp_path, contents)
    resolve_every_range(database, directives, label, description)
    [entity] = [each.id for each in build_tools(database).search_entities(label)]
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("get_mentions", {"entities": [entity]})

    assert not failed
    assert result == [
        {"entity": entity, "item": item, "file": str(location / file), "line": line, "quote": quote}
        for item, file, line, quote in expected
    ]


@pytest.mark.parametrize(
    "locations",
    [
        pytest.param(order, id="-then-".join(order))
        for order in [*permutations(["r", "r/b"]), *permutations(["r", "r/b", "r/b/c"])]
    ],
)
@pytest.mark.parametrize(
    ("contents", "directive", "label", "description"),
    [({"r/b/x.txt": "ledger\n", "r/b/c/y.txt": "ledger\n"}, "text=ledger", "ledger", "table of postings")],
)
def test_get_mentions_cites_the_absolute_path_after_nested_surveys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    locations: tuple[str, ...],
    contents: dict[str, str],
    directive: str,
    label: str,
    description: str,
) -> None:
    """
    Arrange: nested folders, every folder surveyed, in each order, with one name in each file resolved to one entity.
    Act: call get_mentions on the server for the entity.
    Assert: each file is cited by its absolute path.
    """
    database = tmp_path / "atlas.sqlite3"
    for name, data in contents.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(data, encoding="utf-8")
    for location in locations:
        build_tools(database).list_inventory(str(tmp_path / location))
    resolve_every_range(database, [directive], label, description)
    [entity] = [each.id for each in build_tools(database).search_entities(label)]
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("get_mentions", {"entities": [entity]})

    assert not failed
    assert sorted(
        str(row["file"]) for row in TypeAdapter(list[dict[str, JsonValue]]).validate_python(result)
    ) == sorted(str(tmp_path / name) for name in contents)


@pytest.mark.parametrize(
    ("text", "directive", "label", "descriptions"),
    [("see ledger\n", "text=ledger", "ledger", ["table of postings", "list of postings"])],
)
@pytest.mark.parametrize("file", ["f.txt"])
def test_get_mentions_follows_a_merge(
    tmp_path: Path, text: str, directive: str, label: str, descriptions: list[str], file: str
) -> None:
    """
    Arrange: a mention resolved to one entity, and a second entity merged into the first.
    Act: get the mentions of the merged id.
    Assert: the row names the kept id and says which id was sent.
    """
    database, _ = survey_files(tmp_path, {file: text})
    resolve_every_range(database, [directive], label, descriptions[0])
    kept = create_entity(database, label, descriptions[1], [])
    [first] = [each.id for each in build_tools(database).search_entities(label) if each.description == descriptions[0]]
    merge_entities(database, first, kept)

    result = build_tools(database).get_mentions([kept])

    assert [(each.entity, each.redirected_from, each.quote) for each in result] == [
        (first, kept, directive.removeprefix("text="))
    ]


@pytest.mark.parametrize(("unknown", "said"), [("Q999", "- entities is")])
def test_get_mentions_unknown_id_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unknown: str, said: str
) -> None:
    """
    Arrange: a database that DATA_ATLAS_DATABASE names.
    Act: call get_mentions with an id the database does not hold.
    Assert: the call fails with one plain-language line that names the entities argument and the id.
    """
    database = create_database(tmp_path)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("get_mentions", {"entities": [unknown]})

    assert failed
    assert said in message
    assert unknown in message
    with pytest.raises(UnknownEntity):
        build_tools(database).get_mentions([unknown])


def drop_lines(database: Path) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE annotation DROP COLUMN line")
    connection.close()


@pytest.mark.parametrize(
    ("contents", "directive", "label", "description", "line"),
    [({"f.txt": "a\nb\nsee ledger\n"}, "text=ledger", "ledger", "table of postings", 3)],
)
def test_database_marked_before_lines_gains_them(
    tmp_path: Path,
    contents: dict[str, str],
    directive: str,
    label: str,
    description: str,
    line: int,
) -> None:
    """
    Arrange: a resolved mention in a database whose annotations have no line, as dev wrote them, and an unchanged
    file.
    Act: get the mentions of the entity.
    Assert: the mention has its line, computed from its position in the file.
    """
    database, _ = survey_files(tmp_path, contents)
    resolve_every_range(database, [directive], label, description)
    [entity] = [each.id for each in build_tools(database).search_entities(label)]
    drop_lines(database)

    result = build_tools(database).get_mentions([entity])

    assert [each.line for each in result] == [line]


@pytest.mark.parametrize(
    ("kept", "edited", "labels", "description", "line", "added", "said"),
    [
        (
            ("b.sql", "a\nsee ledger\n", "text=ledger"),
            ("a.sql", "see orders\n", "text=orders"),
            ("ledger", "orders"),
            "a database table",
            2,
            "-- a new comment line\n",
            "- entities is",
        )
    ],
)
def test_database_marked_before_lines_keeps_working_after_a_file_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kept: tuple[str, str, str],
    edited: tuple[str, str, str],
    labels: tuple[str, str],
    description: str,
    line: int,
    added: str,
    said: str,
) -> None:
    """
    Arrange: a database whose annotations have no line, with a resolved mention in each of two files. One file has a
    new line added since.
    Act: call status, then get_mentions for the entity of each file.
    Assert: status answers. The mention in the unchanged file has its line. The call for the changed file fails with a
    plain-language line that names its file and quote.
    """
    database, location = survey_files(tmp_path, {kept[0]: kept[1], edited[0]: edited[1]})
    resolve_every_range(database, [kept[2], edited[2]], None, description)
    first, second = (next(each.id for each in build_tools(database).search_entities(label)) for label in labels)
    drop_lines(database)
    (location / edited[0]).write_text(added + edited[1], encoding="utf-8")
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    counted, _, _ = call_tool("status", {})
    found, result, _ = call_tool("get_mentions", {"entities": [first]})
    failed, _, message = call_tool("get_mentions", {"entities": [second]})

    assert not counted
    assert not found
    assert [each["line"] for each in TypeAdapter(list[dict[str, JsonValue]]).validate_python(result)] == [line]
    assert failed
    assert said in message
    assert str(location / edited[0]) in message
    assert edited[2].removeprefix("text=") in message


@pytest.mark.parametrize(
    ("name", "content", "directive", "description", "line", "added"),
    [("a.sql", "a\nsee ledger\n", "text=ledger", "a database table", 2, "-- a new comment line\n")],
)
def test_mention_without_line_gains_it_when_the_file_is_restored(
    tmp_path: Path, name: str, content: str, directive: str, description: str, line: int, added: str
) -> None:
    """
    Arrange: a database whose annotations have no line, opened while the file had a new line added, then the file
    restored to the bytes that were marked.
    Act: get the mentions of the entity.
    Assert: the mention has its line, computed from the restored file.
    """
    database, location = survey_files(tmp_path, {name: content})
    resolve_every_range(database, [directive], None, description)
    [entity] = [each.id for each in build_tools(database).search_entities(directive.removeprefix("text="))]
    drop_lines(database)
    (location / name).write_text(added + content, encoding="utf-8")
    with pytest.raises(NoLine):
        build_tools(database).get_mentions([entity])
    (location / name).write_text(content, encoding="utf-8")

    result = build_tools(database).get_mentions([entity])

    assert [each.line for each in result] == [line]


@pytest.mark.parametrize("empty", ['{"result":[]}'])
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        pytest.param("search_entities", {"search": "zebra"}, id="no-hit"),
        pytest.param("get_mentions", {"entities": ["Q1"]}, id="no-mention"),
        pytest.param("inventory_list", {"location": "{folder}"}, id="no-file"),
    ],
)
def test_an_empty_answer_is_an_empty_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, arguments: dict[str, JsonValue], empty: str
) -> None:
    """
    Arrange: a database that holds only its start terms, and an empty folder.
    Act: call a tool that finds nothing.
    Assert: the reply is an empty list, in its text and in its structured content.
    """
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(create_database(tmp_path)))
    (tmp_path / "repo").mkdir()
    sent = {key: str(tmp_path / "repo") if value == "{folder}" else value for key, value in arguments.items()}

    failed, result, said = call_tool(tool, sent)

    assert (failed, result, said) == (False, list[JsonValue](), empty)
