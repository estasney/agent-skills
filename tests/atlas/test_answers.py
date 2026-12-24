import json
from itertools import permutations
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.tools.entities import get_mentions, search_entities

from .files import survey_files, write_files
from .ranges import resolve_every_range
from .tools import call_tool, find_database, open_store, run_tool, survey_location
from .writes import create_entity, create_store, write_merge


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
                {"id": "Q1", "label": "account", "description": "table of customer accounts", "match": "account"},
                {"id": "Q2", "label": "account", "description": "login account of a user", "match": "account"},
            ],
            id="shared-label",
        ),
        pytest.param(
            [("ledger", "database table of postings", ["ledger_tbl"])],
            "LEDGER_TBL",
            [{"id": "Q1", "label": "ledger", "description": "database table of postings", "match": "ledger_tbl"}],
            id="alias-after-normalization",
        ),
        pytest.param(
            [("Account", "table of customer accounts", list[str]())],
            "  account\t",
            [{"id": "Q1", "label": "Account", "description": "table of customer accounts", "match": "Account"}],
            id="white-space-and-case",
        ),
        pytest.param(
            [("Customer\nAccount", "table of customer accounts", list[str]())],
            "customer account\n",
            [
                {
                    "id": "Q1",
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
    database = find_database(create_store(tmp_path))
    for each in entities:
        create_entity(open_store(database), *each)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("search_entities", {"search": sent})

    assert not failed
    assert result == {"result": expected}


@pytest.mark.parametrize(
    ("entities", "sent", "expected"),
    [
        pytest.param(
            [("customer account", "a person who buys", list[str]()), ("ledger", "table of postings", list[str]())],
            "account",
            [(1, "customer account")],
            id="full-text",
        ),
        pytest.param(
            [("ledger", "table of postings", list[str]())],
            "ledg",
            [(1, "ledger")],
            id="trigram",
        ),
        pytest.param(
            [("customer_account", "table of customer accounts", list[str]())],
            "customerAccount",
            [(1, "customer_account")],
            id="split-words",
        ),
        *(
            pytest.param(
                [(label, "a business term", list[str]()), ("ledger", "table of postings", list[str]())],
                sent,
                [(1, label)],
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
    tmp_path: Path, entities: list[tuple[str, str, list[str]]], sent: str, expected: list[tuple[int, str]]
) -> None:
    """
    Arrange: entities none of whose labels or aliases equal the search after name normalization.
    Act: search.
    Assert: the fallback finds the entity and match names the label or alias that was found.
    """
    database = find_database(create_store(tmp_path))
    for each in entities:
        create_entity(open_store(database), *each)

    result = run_tool(database, search_entities, sent).result

    assert [(each.id, each.match) for each in result] == expected


@pytest.mark.parametrize("sent", ["file", "directory", "instance of", "path"])
def test_search_in_a_new_database_finds_no_word_of_the_export(tmp_path: Path, sent: str) -> None:
    """
    Arrange: a new database.
    Act: search for the name of a class or a property that the export writes.
    Assert: nothing is found.
    """
    database = find_database(create_store(tmp_path))

    result = run_tool(database, search_entities, sent).result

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
    database = find_database(create_store(tmp_path))
    ids = [create_entity(open_store(database), label, f"{description} {index}", []) for index in range(count)]
    monkeypatch.setenv("DATA_ATLAS_CANDIDATE_LIMIT", str(limit))

    result = run_tool(database, search_entities, label).result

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
    database = find_database(create_store(tmp_path))
    for index in range(count):
        create_entity(open_store(database), label, f"{description} {index}", [])
    monkeypatch.setenv("DATA_ATLAS_CANDIDATE_LIMIT", str(limit))

    result = run_tool(database, search_entities, sent).result

    assert len(result) == limit


@pytest.mark.parametrize(("sent", "said"), [(" ", "- search is"), ("\n", "- search is")])
def test_search_of_blank_plain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sent: str, said: str) -> None:
    """
    Arrange: a database that DATA_ATLAS_DATABASE names.
    Act: call search_entities with white space only.
    Assert: the call fails with a plain-language line that names the search argument.
    """
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(find_database(create_store(tmp_path))))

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
    [entity] = [each.id for each in run_tool(database, search_entities, label).result]
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("get_mentions", {"entities": [Letter.ENTITY.format_id(entity)]})

    assert not failed
    assert result == {
        "result": [
            {
                "entity": Letter.ENTITY.format_id(entity),
                "item": item,
                "file": str(location / file),
                "line": line,
                "quote": quote,
            }
            for item, file, line, quote in expected
        ]
    }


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
    write_files(tmp_path, contents)
    for location in locations:
        survey_location(database, str(tmp_path / location))
    resolve_every_range(database, [directive], label, description)
    [entity] = [each.id for each in run_tool(database, search_entities, label).result]
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("get_mentions", {"entities": [Letter.ENTITY.format_id(entity)]})

    assert not failed
    assert sorted(
        str(row["file"]) for row in TypeAdapter(dict[str, list[dict[str, JsonValue]]]).validate_python(result)["result"]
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
    kept = create_entity(open_store(database), label, descriptions[1], [])
    [first] = [
        each.id for each in run_tool(database, search_entities, label).result if each.description == descriptions[0]
    ]
    write_merge(open_store(database), [first, kept])

    result = run_tool(database, get_mentions, [kept]).result

    assert [(each.entity, each.redirected_from, each.quote) for each in result] == [
        (first, kept, directive.removeprefix("text="))
    ]


@pytest.mark.parametrize(("unknown", "said"), [("Q999", "- entities is")])
def test_get_mentions_unknown_id_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unknown: str, said: str
) -> None:
    """
    Arrange: a database that DATA_ATLAS_DATABASE names.
    Act: call get_mentions through the server with an id the database does not hold.
    Assert: the call fails with one plain-language line that names the entities argument and the id.
    """
    database = find_database(create_store(tmp_path))
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("get_mentions", {"entities": [unknown]})

    assert failed
    assert said in message
    assert unknown in message


@pytest.mark.parametrize("said", ["is not an entity in the database"])
@pytest.mark.parametrize("unknown", [999])
def test_get_mentions_of_an_unknown_id_raises(tmp_path: Path, unknown: int, said: str) -> None:
    """
    Arrange: a new database.
    Act: get the mentions of an id the database does not hold.
    Assert: the error is the one for an unknown entity.
    """
    database = find_database(create_store(tmp_path))

    with pytest.raises(Refusal, match=said):
        run_tool(database, get_mentions, [unknown])


@pytest.mark.parametrize("entity", [("ledger", "table of postings")])
@pytest.mark.parametrize(
    ("tool", "arguments", "empty"),
    [
        pytest.param("search_entities", {"search": "zebra"}, '{"result":[]}', id="no-hit"),
        pytest.param("get_mentions", {"entities": ["Q1"]}, '{"result":[]}', id="no-mention"),
        pytest.param("list_inventory", {"location": "{folder}"}, '{"result":[],"unopened":[]}', id="no-file"),
    ],
)
def test_an_empty_answer_is_an_empty_list(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    arguments: dict[str, JsonValue],
    empty: str,
    entity: tuple[str, str],
) -> None:
    """
    Arrange: a database that holds one entity, and an empty folder.
    Act: call a tool that finds nothing.
    Assert: the reply is an empty list, in its text and in its structured content.
    """
    store = create_store(tmp_path)
    create_entity(store, *entity, [])
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(find_database(store)))
    (tmp_path / "repo").mkdir()
    sent = {key: str(tmp_path / "repo") if value == "{folder}" else value for key, value in arguments.items()}

    failed, result, said = call_tool(tool, sent)

    assert (failed, result, said) == (False, json.loads(empty), empty)
