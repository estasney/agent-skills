import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas import log
from agent_skills_mcp.atlas.decisions import Created, Decided, Decision, Match, Matched, New
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.mcp import (
    commit_range,
    count_ranges,
    get_entities,
    get_mentions,
    lease_range,
    list_inventory,
    mark_range,
    merge_entities,
    resolve_range,
    revise_decisions,
)
from agent_skills_mcp.atlas.records import Change, build_server_agent, build_worker_agent
from agent_skills_mcp.problems import format_value
from tests.replies import join_text

from .reads import rebuild, write_edits
from .tools import Clock, build_environment_server, call_store, open_store, run_tool


def survey_text(tmp_path: Path, text: str) -> Path:
    database, location = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    location.mkdir()
    (location / "f.txt").write_text(text, encoding="utf-8")
    run_tool(database, list_inventory, str(location))
    return database


def create_entities(database: Path, terms: list[tuple[str, str]]) -> list[str]:
    store = open_store(database)
    return write_edits(store, build_server_agent(), [Create(label=label, description=each) for label, each in terms])


def build_match(item: str, entity: str) -> Matched:
    return Matched(match=Match(item=item, entity=entity))


def finish_range(database: Path, names: list[str], entity: str) -> str:
    leased = run_tool(database, lease_range)
    [item] = run_tool(database, mark_range, leased.range, [f"text={name}" for name in names])
    run_tool(database, commit_range, leased.range)
    run_tool(database, resolve_range, leased.range, [build_match(item.id, entity)])
    run_tool(database, commit_range, leased.range)
    return item.id


def read_quotes(database: Path, entity: str) -> list[str]:
    return [each.quote for each in run_tool(database, get_mentions, [entity])]


def list_changes(database: Path) -> list[Change]:
    store = open_store(database)
    return call_store(store, log.list_changes)


def call_tool(name: str, arguments: dict[str, JsonValue]) -> tuple[bool, JsonValue, str]:
    async def run() -> tuple[bool, JsonValue, str]:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool(name, arguments, raise_on_error=False)
            said = join_text(result.content)
            return result.is_error, result.structured_content, said

    return asyncio.run(run())


def parametrize_corrections() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("text", "names", "terms"),
        [("acct = ACCT\n", ["acct", "ACCT"], [("ledger", "table of postings"), ("account", "table of accounts")])],
    )


@parametrize_corrections()
def test_a_match_corrected_and_corrected_back_keeps_the_full_history(
    tmp_path: Path, text: str, names: list[str], terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished range whose item is matched to the first of two entities.
    Act: revise the match to the second entity, then back to the first.
    Assert: the mentions end on the first entity, both entities keep the spellings as aliases, and the change log has
    each move under the worker's agent.
    """
    database = survey_text(tmp_path, text)
    first, second = create_entities(database, terms)
    start = len(list_changes(database))
    item = finish_range(database, names, first)

    replies = [run_tool(database, revise_decisions, [build_match(item, entity)]) for entity in (second, first)]

    assert replies == [[Decided(item=item, entity=second)], [Decided(item=item, entity=first)]]
    assert (read_quotes(database, first), read_quotes(database, second)) == (names, [])
    assert [each.aliases for each in run_tool(database, get_entities, [first, second])] == [
        sorted(names),
        sorted(names),
    ]
    changes = list_changes(database)[start:]
    assert [
        (each.entity, len(each.body.mentions_added), len(each.body.mentions_removed), each.agent) for each in changes
    ] == [
        (entity, added, removed, build_worker_agent())
        for entity, added, removed in (
            (first, len(names), 0),
            (first, 0, len(names)),
            (second, len(names), 0),
            (second, 0, len(names)),
            (first, len(names), 0),
        )
    ]


@parametrize_corrections()
def test_a_rebuild_after_corrections_gives_the_same_mentions(
    tmp_path: Path, text: str, names: list[str], terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished item whose match was revised to a second entity and back to the first.
    Act: rebuild the tables from the change log.
    Assert: the first entity has every mention, and the second has none.
    """
    database = survey_text(tmp_path, text)
    first, second = create_entities(database, terms)
    item = finish_range(database, names, first)
    for entity in (second, first):
        run_tool(database, revise_decisions, [build_match(item, entity)])

    rebuild(open_store(database))

    assert (read_quotes(database, first), read_quotes(database, second)) == (names, [])


@pytest.mark.parametrize(("text", "name"), [("see acct\n", "acct")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings")]])
@pytest.mark.parametrize(("label", "description"), [("account", "table of accounts")])
def test_a_create_after_a_match_moves_the_mentions_to_the_new_entity(
    tmp_path: Path, text: str, name: str, terms: list[tuple[str, str]], label: str, description: str
) -> None:
    """
    Arrange: a finished range whose item is matched to an entity.
    Act: revise the match to a create.
    Assert: the new entity has the terms, the spelling and the mention. The first entity keeps the alias. The range
    stays done.
    """
    database = survey_text(tmp_path, text)
    [wrong] = create_entities(database, terms)
    item = finish_range(database, [name], wrong)
    before = run_tool(database, count_ranges)

    [result] = run_tool(
        database, revise_decisions, [Created(create=New(item=item, label=label, description=description))]
    )

    [found, old] = run_tool(database, get_entities, [result.entity, wrong])
    assert (found.label, found.description, found.aliases) == (label, description, [name])
    assert (read_quotes(database, result.entity), read_quotes(database, wrong)) == ([name], [])
    assert old.aliases == [name]
    assert run_tool(database, count_ranges) == before


@pytest.mark.parametrize(("text", "name"), [("see acct\n", "acct")])
@pytest.mark.parametrize(
    "terms", [[("ledger", "table of postings"), ("account", "table of accounts"), ("client", "table of clients")]]
)
def test_a_match_on_a_merged_id_lands_on_the_kept_entity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, name: str, terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished item matched to one entity, and two other entities merged.
    Act: revise the match to the merged id through the server.
    Assert: the reply has the kept entity and the id that was sent, and the kept entity has the mention.
    """
    database = survey_text(tmp_path, text)
    wrong, kept, gone = create_entities(database, terms)
    item = finish_range(database, [name], wrong)
    run_tool(database, merge_entities, [kept, gone])
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("revise", {"decisions": [{"match": {"item": item, "entity": gone}}]})

    assert not failed
    assert result == {"result": [{"item": item, "entity": kept, "redirected_from": gone}]}
    assert read_quotes(database, kept) == [name]


@pytest.mark.parametrize(("text", "name"), [("see acct\n", "acct")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings"), ("account", "table of accounts")]])
@pytest.mark.parametrize("file", ["repo/f.txt"])
def test_a_match_is_corrected_after_its_file_is_gone(
    tmp_path: Path, text: str, name: str, terms: list[tuple[str, str]], file: str
) -> None:
    """
    Arrange: a finished item, and its file deleted.
    Act: revise the match.
    Assert: the mention is on the new entity.
    """
    database = survey_text(tmp_path, text)
    wrong, right = create_entities(database, terms)
    item = finish_range(database, [name], wrong)
    (tmp_path / file).unlink()

    run_tool(database, revise_decisions, [build_match(item, right)])

    assert (read_quotes(database, wrong), read_quotes(database, right)) == ([], [name])


@pytest.mark.parametrize(("text", "name"), [("see acct\n", "acct")])
@pytest.mark.parametrize(
    "terms", [[("ledger", "table of postings"), ("account", "table of accounts"), ("client", "table of clients")]]
)
def test_two_agents_revising_one_item_both_stay_in_the_history(
    tmp_path: Path, text: str, name: str, terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished item matched to one entity.
    Act: two agents revise it at the same time, each to another entity.
    Assert: the mention is on the entity of the later revision only, and the change log has both revisions.
    """
    database = survey_text(tmp_path, text)
    wrong, *others = create_entities(database, terms)
    item = finish_range(database, [name], wrong)
    start = len(list_changes(database))
    sent: list[list[Decision]] = [[build_match(item, entity)] for entity in others]

    with ThreadPoolExecutor(len(others)) as pool:
        replies = list(pool.map(partial(run_tool, database, revise_decisions), sent))

    gained = [each.entity for each in list_changes(database)[start:] if each.body.mentions_added]
    assert [each.entity for reply in replies for each in reply] == others
    assert sorted(gained) == sorted(others)
    assert {entity: read_quotes(database, entity) for entity in (wrong, *others)} == {
        wrong: [],
        gained[0]: [],
        gained[1]: [name],
    }


@pytest.mark.parametrize(("text", "name"), [("see acct\n", "acct")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings"), ("account", "table of accounts")]])
@pytest.mark.parametrize("abandoned", [0, 2])
@pytest.mark.parametrize("later", [10_000.0])
def test_a_mention_found_with_get_mentions_is_corrected_with_revise(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    name: str,
    terms: list[tuple[str, str]],
    abandoned: int,
    later: float,
) -> None:
    """
    Arrange: a finished item matched to the wrong entity, in a range that earlier leases marked and did not commit.
    Act: get the mentions of the wrong entity from the server, and send the item of the row to revise.
    Assert: the row has the item of the committed mark stage, and get_mentions gives the same row on the right entity.
    """
    database = survey_text(tmp_path, text)
    wrong, right = create_entities(database, terms)
    for lease in range(abandoned):
        clock = Clock(datetime.now(UTC) - timedelta(seconds=(abandoned - lease) * later))
        leased = run_tool(database, lease_range, read_time=clock)
        run_tool(database, mark_range, leased.range, [f"text={name}"], read_time=clock)
    item = finish_range(database, [name], wrong)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    before = call_tool("get_mentions", {"entities": [wrong]})[1]
    [row] = TypeAdapter(dict[str, list[dict[str, JsonValue]]]).validate_python(before)["result"]
    failed, _, _ = call_tool("revise", {"decisions": [{"match": {"item": row["item"], "entity": right}}]})

    assert not failed
    assert row["item"] == item
    assert call_tool("get_mentions", {"entities": [right]})[1] == {"result": [{**row, "entity": right}]}


@pytest.mark.parametrize(("text", "limit"), [("ledger\npostings\njournal\n", "9")])
@pytest.mark.parametrize(("done", "waiting", "open_mark"), [("ledger", "postings", "journal")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings"), ("ledger", "paper book")]])
@pytest.mark.parametrize(
    ("decisions", "lines"),
    [
        pytest.param(
            [{"match": {"item": "M1", "entity": "Q6"}}, {"match": {"item": "M2", "entity": "Q6"}}],
            [
                '- decisions[1] is {"match": {"item": "M2", "entity": "Q6"}}. The range of M2 is not '
                "finished. M2 is decided with resolve under its lease. Use resolve for this decision."
            ],
            id="unfinished-range-refuses-the-whole-call",
        ),
        pytest.param(
            [{"match": {"item": "M3", "entity": "Q6"}}],
            [
                '- decisions[0] is {"match": {"item": "M3", "entity": "Q6"}}. M3 comes from a mark stage '
                "that was not committed. Use an M id of an item of a finished range."
            ],
            id="mark-stage-not-committed",
        ),
        pytest.param(
            [{"match": {"item": "M99999999999999999999", "entity": "Q6"}}],
            [
                '- decisions[0] is {"match": {"item": "M99999999999999999999", "entity": "Q6"}}. '
                "M99999999999999999999 is not an item in the database. Use an M id of an item of a "
                "finished range."
            ],
            id="unknown-item",
        ),
        pytest.param(
            [{"match": {"item": "M1", "entity": "Q1"}}],
            [
                '- decisions[0] is {"match": {"item": "M1", "entity": "Q1"}}. Q1 is a built-in class or '
                "property. It cannot be matched, merged or edited. Use an entity other than Q1."
            ],
            id="built-in-entity",
        ),
        pytest.param(
            [{"create": {"item": "M1", "label": "Ledger", "description": "paper  book"}}],
            [
                '- decisions[0] is {"create": {"item": "M1", "label": "Ledger", "description": "paper  '
                'book"}}. Q6 already has this label and description. Use a match on Q6. Send '
                '{"match":{"item":…,"entity":"Q6"}}. Or use a create whose label or description tells the '
                "new entity apart."
            ],
            id="create-like-an-existing-entity",
        ),
        pytest.param(
            [{"match": {"item": "M1", "entity": "Q5"}}, {"match": {"item": "M1", "entity": "Q6"}}],
            [
                f'- decisions[{index}] is {{"match": {{"item": "M1", "entity": "{entity}"}}}}. M1 has more '
                "than one decision in this call. Use one decision per item in a call."
                for index, entity in enumerate(["Q5", "Q6"])
            ],
            id="two-decisions-for-one-item",
        ),
    ],
)
def test_refused_revision_says_why_and_changes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    limit: str,
    done: str,
    waiting: str,
    open_mark: str,
    terms: list[tuple[str, str]],
    decisions: list[JsonValue],
    lines: list[str],
) -> None:
    """
    Arrange: a file (Q4) of three ranges and two entities (Q5, Q6). The first range is finished with its item (M1)
    matched to Q5. The second has its mark stage committed (M2). The third has a mark that is not committed (M3).
    Act: send a revise call that cannot be done.
    Assert: the error has one plain line per refused decision, and the change log and the status are unchanged.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database = survey_text(tmp_path, text)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    finish_range(database, [done], create_entities(database, terms)[0])
    second = run_tool(database, lease_range)
    run_tool(database, mark_range, second.range, [f"text={waiting}"])
    run_tool(database, commit_range, second.range)
    run_tool(database, mark_range, run_tool(database, lease_range).range, [f"text={open_mark}"])
    before = list_changes(database), run_tool(database, count_ranges)

    failed, _, message = call_tool("revise", {"decisions": decisions})

    assert failed
    assert message.splitlines()[1:] == lines
    assert (list_changes(database), run_tool(database, count_ranges)) == before


@pytest.mark.parametrize(("text", "names"), [("ledger ledgers\n", ["ledger,-%20", "ledgers"])])
@pytest.mark.parametrize("terms", [[("journal", "book of entries")]])
@pytest.mark.parametrize(("label", "description"), [("general ledger", "table of postings")])
@pytest.mark.parametrize("tool", ["resolve", "revise"])
def test_one_entity_created_twice_in_a_call_names_the_other_decision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    names: list[str],
    terms: list[tuple[str, str]],
    label: str,
    description: str,
    tool: str,
) -> None:
    """
    Arrange: a range with two items, at stage resolve for resolve and finished for revise.
    Act: create an entity with the same label and description for both items in one call.
    Assert: the error names the decision that creates the entity and gives no entity id, and nothing is stored.
    """
    database = survey_text(tmp_path, text)
    [entity] = create_entities(database, terms)
    leased = run_tool(database, lease_range)
    items = [each.id for each in run_tool(database, mark_range, leased.range, [f"text={name}" for name in names])]
    run_tool(database, commit_range, leased.range)
    if tool == "revise":
        run_tool(database, resolve_range, leased.range, [build_match(item, entity) for item in items])
        run_tool(database, commit_range, leased.range)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    decisions: list[JsonValue] = [
        {"create": {"item": item, "label": label, "description": description}} for item in items
    ]
    held: dict[str, JsonValue] = {"range": leased.range} if tool == "resolve" else {}
    before = list_changes(database)

    failed, _, message = call_tool(tool, {**held, "decisions": decisions})

    assert failed
    assert message.splitlines()[1:] == [
        f"- decisions[1] is {format_value(decisions[1])}. decisions[0] in this call creates an entity with this "
        "label and description. Use one create for that entity in this call and match its id in "
        "a later call. Or use a create whose label or description tells the new entity apart."
    ]
    assert list_changes(database) == before
