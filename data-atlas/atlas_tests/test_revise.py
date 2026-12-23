import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from data_atlas.decisions import Created, Decided, Decision, Match, Matched, New
from data_atlas.editing import Create
from data_atlas.mcp import build_server
from data_atlas.problems import format_value
from data_atlas.records import Change, build_server_agent, build_worker_agent

from .commands import commit, lease_range, mark, merge, open_store, resolve, revise, survey
from .commands import count_ranges as status
from .commands import find_mentions as mentions
from .commands import read_entities as lookup
from .reads import rebuild, write_edits


def survey_text(tmp_path: Path, text: str) -> Path:
    database, location = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    location.mkdir()
    (location / "f.txt").write_text(text, encoding="utf-8")
    survey(database, location)
    return database


def create_entities(database: Path, terms: list[tuple[str, str]]) -> list[str]:
    store = open_store(database)
    try:
        return write_edits(
            store, build_server_agent(), [Create(label=label, description=each) for label, each in terms]
        )
    finally:
        store.database.close()


def build_match(item: str, entity: str) -> Matched:
    return Matched(match=Match(item=item, entity=entity))


def finish_range(database: Path, names: list[str], entity: str) -> str:
    leased = lease_range(database)
    [item] = mark(database, leased.range, [f"text={name}" for name in names])
    commit(database, leased.range)
    resolve(database, leased.range, [build_match(item.id, entity)])
    commit(database, leased.range)
    return item.id


def read_quotes(database: Path, entity: str) -> list[str]:
    return [each.quote for each in mentions(database, [entity])]


def list_changes(database: Path) -> list[Change]:
    store = open_store(database)
    try:
        return store.log.list_changes()
    finally:
        store.database.close()


def call_tool(name: str, arguments: dict[str, JsonValue]) -> tuple[bool, JsonValue, str]:
    async def run() -> tuple[bool, JsonValue, str]:
        async with Client(build_server()) as client:
            result = await client.call_tool(name, arguments, raise_on_error=False)
            said = "\n".join(getattr(each, "text", "") for each in result.content)
            return result.is_error, result.structured_content, said

    return asyncio.run(run())


@pytest.mark.parametrize(("text", "names"), [("acct = ACCT\n", ["acct", "ACCT"])])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings"), ("account", "table of accounts")]])
def test_a_match_corrected_and_corrected_back_keeps_the_full_history(
    tmp_path: Path, text: str, names: list[str], terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished range whose item is matched to the first of two entities.
    Act: revise the match to the second entity, then back to the first.
    Assert: the mentions end on the first entity, both entities keep the spellings as aliases, the change log has each
    move under the worker's agent, and a rebuild from it gives the same mentions.
    """
    database = survey_text(tmp_path, text)
    first, second = create_entities(database, terms)
    start = len(list_changes(database))
    item = finish_range(database, names, first)

    replies = [revise(database, [build_match(item, entity)]) for entity in (second, first)]

    assert replies == [[Decided(item=item, entity=second)], [Decided(item=item, entity=first)]]
    assert (read_quotes(database, first), read_quotes(database, second)) == (names, [])
    assert [each.aliases for each in lookup(database, [first, second])] == [sorted(names), sorted(names)]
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
    store = open_store(database)
    rebuild(store)
    store.database.close()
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
    Assert: the new entity has the terms, the spelling and the mention; the first entity keeps the alias; the range
    stays done.
    """
    database = survey_text(tmp_path, text)
    [wrong] = create_entities(database, terms)
    item = finish_range(database, [name], wrong)
    before = status(database)

    [result] = revise(database, [Created(create=New(item=item, label=label, description=description))])

    [found, old] = lookup(database, [result.entity, wrong])
    assert (found.label, found.description, found.aliases) == (label, description, [name])
    assert (read_quotes(database, result.entity), read_quotes(database, wrong)) == ([name], [])
    assert old.aliases == [name]
    assert status(database) == before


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
    merge(database, [kept, gone])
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

    revise(database, [build_match(item, right)])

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
        replies = list(pool.map(revise, [database] * len(others), sent))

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
        monkeypatch.setattr("data_atlas.chunks.read_time", partial(float, lease * later))
        mark(database, lease_range(database).range, [f"text={name}"])
    monkeypatch.setattr("data_atlas.chunks.read_time", partial(float, abandoned * later))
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
                '- decisions[1]: sent {"match": {"item": "M2", "entity": "Q6"}}. Problem: the range of M2 is not '
                "finished; M2 is decided with resolve under its lease. Accepted: this decision in a call to "
                "resolve."
            ],
            id="unfinished-range-refuses-the-whole-call",
        ),
        pytest.param(
            [{"match": {"item": "M3", "entity": "Q6"}}],
            [
                '- decisions[0]: sent {"match": {"item": "M3", "entity": "Q6"}}. Problem: M3 comes from a mark stage '
                "that was not committed. "
                "Accepted: an M id of an item of a finished range."
            ],
            id="mark-stage-not-committed",
        ),
        pytest.param(
            [{"match": {"item": "M99999999999999999999", "entity": "Q6"}}],
            [
                '- decisions[0]: sent {"match": {"item": "M99999999999999999999", "entity": "Q6"}}. Problem: '
                "M99999999999999999999 is not an item in the database. "
                "Accepted: an M id of an item of a finished range."
            ],
            id="unknown-item",
        ),
        pytest.param(
            [{"match": {"item": "M1", "entity": "Q1"}}],
            [
                '- decisions[0]: sent {"match": {"item": "M1", "entity": "Q1"}}. Problem: Q1 is a built-in class or '
                "property; it cannot be matched, merged or edited. "
                "Accepted: an entity other than Q1, which is a built-in class or property."
            ],
            id="built-in-entity",
        ),
        pytest.param(
            [{"create": {"item": "M1", "label": "Ledger", "description": "paper  book"}}],
            [
                '- decisions[0]: sent {"create": {"item": "M1", "label": "Ledger", "description": "paper  book"}}. '
                "Problem: Q6 already has this label and description. "
                'Accepted: a match on Q6, {"match":{"item":…,"entity":"Q6"}}, or a create whose label or description '
                "tells the new entity apart."
            ],
            id="create-like-an-existing-entity",
        ),
        pytest.param(
            [{"match": {"item": "M1", "entity": "Q5"}}, {"match": {"item": "M1", "entity": "Q6"}}],
            [
                f'- decisions[{index}]: sent {{"match": {{"item": "M1", "entity": "{entity}"}}}}. Problem: M1 has more '
                "than one decision in this call. Accepted: one decision per item in a call."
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
    Arrange: a file (Q4) of three ranges and two entities (Q5, Q6): the first range is finished with its item (M1)
    matched to Q5, the second has its mark stage committed (M2), and the third has a mark that is not committed (M3).
    Act: send a revise call that cannot be done.
    Assert: the error has one plain line per refused decision, and the change log and the status are unchanged.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database = survey_text(tmp_path, text)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    finish_range(database, [done], create_entities(database, terms)[0])
    second = lease_range(database)
    mark(database, second.range, [f"text={waiting}"])
    commit(database, second.range)
    mark(database, lease_range(database).range, [f"text={open_mark}"])
    before = list_changes(database), status(database)

    failed, _, message = call_tool("revise", {"decisions": decisions})

    assert failed
    assert message.splitlines()[1:] == lines
    assert (list_changes(database), status(database)) == before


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
    leased = lease_range(database)
    items = [each.id for each in mark(database, leased.range, [f"text={name}" for name in names])]
    commit(database, leased.range)
    if tool == "revise":
        resolve(database, leased.range, [build_match(item, entity) for item in items])
        commit(database, leased.range)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    decisions: list[JsonValue] = [
        {"create": {"item": item, "label": label, "description": description}} for item in items
    ]
    held: dict[str, JsonValue] = {"range": leased.range} if tool == "resolve" else {}
    before = list_changes(database)

    failed, _, message = call_tool(tool, {**held, "decisions": decisions})

    assert failed
    assert message.splitlines()[1:] == [
        f"- decisions[1]: sent {format_value(decisions[1])}. Problem: decisions[0] in this call creates an entity with this "
        "label and description. Accepted: one create for that entity in this call, then a match on the id from its "
        "reply in a later call; or a create whose label or description tells the new entity apart."
    ]
    assert list_changes(database) == before
