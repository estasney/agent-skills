from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter
from time_machine import Traveller

from agent_skills_mcp.atlas.models import changes
from agent_skills_mcp.atlas.models.extraction import Decided, Leased
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.entities import get_entities, get_mentions, merge_entities
from agent_skills_mcp.atlas.tools.extraction import commit, count_ranges, mark, resolve, revise
from agent_skills_mcp.atlas.tools.schema import format_value

from .files import survey_files
from .ranges import build_create, build_match, finish_range, lease_next_range
from .reads import list_changes
from .tools import call_tool, run_tool, send_accepted, serve_together
from .writes import create_entities


def read_quotes(settings: Settings, entity: int) -> list[str]:
    return [each.quote for each in run_tool(settings, get_mentions, [entity]).result]


def parametrize_corrections() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("contents", "names", "terms"),
        [
            (
                {"f.txt": "acct = ACCT\n"},
                ["acct", "ACCT"],
                [("ledger", "table of postings"), ("account", "table of accounts")],
            )
        ],
    )


@parametrize_corrections()
def test_a_match_corrected_and_corrected_back_keeps_the_full_history(
    tmp_path: Path, contents: dict[str, str], names: list[str], terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished range whose item is matched to the first of two entities.
    Act: revise the match to the second entity, then back to the first.
    Assert: the mentions end on the first entity, both entities keep the spellings as aliases, and the change log has
    each move under the worker's agent.
    """
    settings, _ = survey_files(tmp_path, contents)
    first, second = create_entities(settings.get_engine(), terms)
    start = len(list_changes(settings))
    item = finish_range(settings, lease_next_range(settings), [f"text={name}" for name in names], first)

    replies = [run_tool(settings, revise, [build_match(item, entity)]).result for entity in (second, first)]

    assert replies == [[Decided(item=item, entity=second)], [Decided(item=item, entity=first)]]
    assert (read_quotes(settings, first), read_quotes(settings, second)) == (names, [])
    assert [each.aliases for each in run_tool(settings, get_entities, [first, second]).result] == [
        sorted(names),
        sorted(names),
    ]
    made = [
        (each.agent, each.body) for each in list_changes(settings)[start:] if isinstance(each.body, changes.Decided)
    ]
    assert made == [
        (changes.WORKER_AGENT, changes.Decided(item=item, before=before, after=after))
        for before, after in ((None, first), (first, second), (second, first))
    ]


@pytest.mark.parametrize(("contents", "name"), [({"f.txt": "see acct\n"}, "acct")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings")]])
@pytest.mark.parametrize(("label", "description"), [("account", "table of accounts")])
def test_a_create_after_a_match_moves_the_mentions_to_the_new_entity(
    tmp_path: Path, contents: dict[str, str], name: str, terms: list[tuple[str, str]], label: str, description: str
) -> None:
    """
    Arrange: a finished range whose item is matched to an entity.
    Act: revise the match to a create.
    Assert: the new entity has the terms, the spelling and the mention. The first entity keeps the alias. The range
    stays done.
    """
    settings, _ = survey_files(tmp_path, contents)
    [wrong] = create_entities(settings.get_engine(), terms)
    item = finish_range(settings, lease_next_range(settings), [f"text={name}"], wrong)
    before = run_tool(settings, count_ranges)

    [result] = run_tool(settings, revise, [build_create(item, label, description)]).result

    [found, old] = run_tool(settings, get_entities, [result.entity, wrong]).result
    assert (found.label, found.description, found.aliases) == (label, description, [name])
    assert (read_quotes(settings, result.entity), read_quotes(settings, wrong)) == ([name], [])
    assert old.aliases == [name]
    assert run_tool(settings, count_ranges) == before


@pytest.mark.parametrize(("contents", "name"), [({"f.txt": "see acct\n"}, "acct")])
@pytest.mark.parametrize(
    "terms", [[("ledger", "table of postings"), ("account", "table of accounts"), ("client", "table of clients")]]
)
def test_a_match_on_a_merged_id_lands_on_the_kept_entity(
    tmp_path: Path, contents: dict[str, str], name: str, terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished item matched to one entity, and two other entities merged.
    Act: revise the match to the merged id through the server.
    Assert: the reply has the kept entity and the id that was sent, and the kept entity has the mention.
    """
    settings, _ = survey_files(tmp_path, contents)
    wrong, kept, gone = create_entities(settings.get_engine(), terms)
    item = finish_range(settings, lease_next_range(settings), [f"text={name}"], wrong)
    run_tool(settings, merge_entities, [kept, gone])

    failed, result, _ = call_tool(
        settings,
        "revise",
        {"decisions": [{"match": {"item": Letter.ITEM.format_id(item), "entity": Letter.ENTITY.format_id(gone)}}]},
    )

    assert not failed
    assert result == {
        "result": [
            {
                "item": Letter.ITEM.format_id(item),
                "entity": Letter.ENTITY.format_id(kept),
                "redirected_from": Letter.ENTITY.format_id(gone),
            }
        ]
    }
    assert read_quotes(settings, kept) == [name]


@pytest.mark.parametrize(("contents", "name"), [({"f.txt": "see acct\n"}, "acct")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings"), ("account", "table of accounts")]])
@pytest.mark.parametrize("file", ["repo/f.txt"])
def test_a_match_is_corrected_after_its_file_is_gone(
    tmp_path: Path, contents: dict[str, str], name: str, terms: list[tuple[str, str]], file: str
) -> None:
    """
    Arrange: a finished item, and its file deleted.
    Act: revise the match.
    Assert: the mention is on the new entity.
    """
    settings, _ = survey_files(tmp_path, contents)
    wrong, right = create_entities(settings.get_engine(), terms)
    item = finish_range(settings, lease_next_range(settings), [f"text={name}"], wrong)
    (tmp_path / file).unlink()

    run_tool(settings, revise, [build_match(item, right)])

    assert (read_quotes(settings, wrong), read_quotes(settings, right)) == ([], [name])


@pytest.mark.parametrize(("contents", "name"), [({"f.txt": "see acct\n"}, "acct")])
@pytest.mark.parametrize(
    "terms", [[("ledger", "table of postings"), ("account", "table of accounts"), ("client", "table of clients")]]
)
def test_two_agents_revising_one_item_both_stay_in_the_history(
    tmp_path: Path, contents: dict[str, str], name: str, terms: list[tuple[str, str]]
) -> None:
    """
    Arrange: a finished item matched to one entity.
    Act: two agents revise it on one server at the same time, each to another entity.
    Assert: the mention is on the entity of the later revision only, and the change log has both revisions.
    """
    settings, _ = survey_files(tmp_path, contents)
    wrong, *others = create_entities(settings.get_engine(), terms)
    item = finish_range(settings, lease_next_range(settings), [f"text={name}"], wrong)
    start = len(list_changes(settings))
    sent = [Letter.ENTITY.format_id(entity) for entity in others]

    replies = serve_together(
        settings,
        [
            partial(
                send_accepted,
                name="revise",
                arguments={"decisions": [{"match": {"item": Letter.ITEM.format_id(item), "entity": entity}}]},
            )
            for entity in sent
        ],
    )

    gained = [each.entity for each in list_changes(settings)[start:] if isinstance(each.body, changes.Decided)]
    assert replies == [{"result": [{"item": Letter.ITEM.format_id(item), "entity": entity}]} for entity in sent]
    assert sorted(gained) == sorted(others)
    assert {entity: read_quotes(settings, entity) for entity in (wrong, *others)} == {
        wrong: [],
        gained[0]: [],
        gained[1]: [name],
    }


@pytest.mark.parametrize(("contents", "name"), [({"f.txt": "see acct\n"}, "acct")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings"), ("account", "table of accounts")]])
@pytest.mark.parametrize("abandoned", [0, 2])
@pytest.mark.parametrize("later", [10_000.0])
def test_a_mention_found_with_get_mentions_is_corrected_with_revise(
    tmp_path: Path,
    clock: Traveller,
    contents: dict[str, str],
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
    settings, _ = survey_files(tmp_path, contents)
    wrong, right = create_entities(settings.get_engine(), terms)
    start = datetime.now(UTC)
    for lease in range(abandoned):
        clock.move_to(start - timedelta(seconds=(abandoned - lease) * later))
        leased = lease_next_range(settings)
        run_tool(settings, mark, leased.range, [f"text={name}"])
    clock.move_to(start)
    item = finish_range(settings, lease_next_range(settings), [f"text={name}"], wrong)
    sent, chosen = Letter.ENTITY.format_id(wrong), Letter.ENTITY.format_id(right)

    before = call_tool(settings, "get_mentions", {"entities": [sent]})[1]
    [row] = TypeAdapter(dict[str, list[dict[str, JsonValue]]]).validate_python(before)["result"]
    failed, _, _ = call_tool(settings, "revise", {"decisions": [{"match": {"item": row["item"], "entity": chosen}}]})

    assert not failed
    assert row["item"] == Letter.ITEM.format_id(item)
    assert call_tool(settings, "get_mentions", {"entities": [chosen]})[1] == {"result": [{**row, "entity": chosen}]}


@pytest.mark.parametrize(("contents", "limit"), [({"f.txt": "ledger\npostings\njournal\n"}, 9)])
@pytest.mark.parametrize(("done", "waiting", "open_mark"), [("ledger", "postings", "journal")])
@pytest.mark.parametrize("terms", [[("ledger", "table of postings"), ("ledger", "paper book")]])
@pytest.mark.parametrize(
    ("decisions", "lines"),
    [
        pytest.param(
            [{"match": {"item": "M1", "entity": "Q4"}}, {"match": {"item": "M2", "entity": "Q4"}}],
            [
                '- decisions[1] is {"match": {"item": "M2", "entity": "Q4"}}. The range of M2 is not '
                "finished. M2 is decided with resolve under its lease. Use resolve for this decision."
            ],
            id="unfinished-range-refuses-the-whole-call",
        ),
        pytest.param(
            [{"match": {"item": "M3", "entity": "Q4"}}],
            [
                '- decisions[0] is {"match": {"item": "M3", "entity": "Q4"}}. M3 comes from a mark stage '
                "that was not committed. Use an M id of an item of a finished range."
            ],
            id="mark-stage-not-committed",
        ),
        pytest.param(
            [{"match": {"item": "M999", "entity": "Q4"}}],
            [
                '- decisions[0] is {"match": {"item": "M999", "entity": "Q4"}}. '
                "M999 is not an item in the database. Use an M id of an item of a "
                "finished range."
            ],
            id="unknown-item",
        ),
        pytest.param(
            [{"create": {"item": "M1", "label": "Ledger", "description": "paper  book"}}],
            [
                '- decisions[0] is {"create": {"item": "M1", "label": "Ledger", "description": "paper  '
                'book"}}. Q4 already has this label and description. Use a match on Q4. Send '
                '{"match":{"item":…,"entity":"Q4"}}. Or use a create whose label or description tells the '
                "new entity apart."
            ],
            id="create-like-an-existing-entity",
        ),
        pytest.param(
            [{"match": {"item": "M1", "entity": "Q3"}}, {"match": {"item": "M1", "entity": "Q4"}}],
            [
                f'- decisions[{index}] is {{"match": {{"item": "M1", "entity": "{entity}"}}}}. M1 has more '
                "than one decision in this call. Use one decision per item in a call."
                for index, entity in enumerate(["Q3", "Q4"])
            ],
            id="two-decisions-for-one-item",
        ),
    ],
)
def test_refused_revision_says_why_and_changes_nothing(
    tmp_path: Path,
    contents: dict[str, str],
    limit: int,
    done: str,
    waiting: str,
    open_mark: str,
    terms: list[tuple[str, str]],
    decisions: list[JsonValue],
    lines: list[str],
) -> None:
    """
    Arrange: a file (Q2) of three ranges and two entities (Q3, Q4). The first range is finished with its item (M1)
    matched to Q3. The second has its mark stage committed (M2). The third has a mark that is not committed (M3).
    Act: send a revise call that cannot be done.
    Assert: the error has one plain line per refused decision, and the change log and the status are unchanged.
    """
    settings, _ = survey_files(tmp_path, contents, range_max=limit)
    finish_range(
        settings,
        lease_next_range(settings),
        [f"text={done}"],
        create_entities(settings.get_engine(), terms)[0],
    )
    second = lease_next_range(settings)
    run_tool(settings, mark, second.range, [f"text={waiting}"])
    run_tool(settings, commit, second.range)
    run_tool(settings, mark, lease_next_range(settings).range, [f"text={open_mark}"])
    before = list_changes(settings), run_tool(settings, count_ranges)

    failed, _, message = call_tool(settings, "revise", {"decisions": decisions})

    assert failed
    assert message.splitlines()[1:] == lines
    assert (list_changes(settings), run_tool(settings, count_ranges)) == before


def parametrize_twin_creates() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("contents", "names", "label", "description"),
        [({"f.txt": "ledger ledgers\n"}, ["ledger,-%20", "ledgers"], "general ledger", "table of postings")],
    )


def mark_two_items(base: Path, contents: dict[str, str], names: list[str]) -> tuple[Settings, Leased, list[int]]:
    settings, _ = survey_files(base, contents)
    leased = lease_next_range(settings)
    items = [each.id for each in run_tool(settings, mark, leased.range, [f"text={name}" for name in names]).result]
    run_tool(settings, commit, leased.range)
    return settings, leased, items


def build_twin_creates(items: list[int], label: str, description: str) -> list[JsonValue]:
    return [
        {"create": {"item": Letter.ITEM.format_id(item), "label": label, "description": description}} for item in items
    ]


def describe_second_create(decision: JsonValue) -> list[str]:
    return [
        f"- decisions[1] is {format_value(decision)}. decisions[0] in this call creates an entity with this "
        "label and description. Use one create for that entity in this call and match its id in "
        "a later call. Or use a create whose label or description tells the new entity apart."
    ]


@parametrize_twin_creates()
def test_resolve_with_one_entity_created_twice_names_the_other_decision(
    tmp_path: Path, contents: dict[str, str], names: list[str], label: str, description: str
) -> None:
    """
    Arrange: a range at stage resolve with two items.
    Act: call resolve with a create for each item, both with the same label and description.
    Assert: the error names the decision that creates the entity and gives no entity id, and nothing is stored.
    """
    settings, leased, items = mark_two_items(tmp_path, contents, names)
    decisions = build_twin_creates(items, label, description)
    before = list_changes(settings)

    failed, _, message = call_tool(
        settings, "resolve", {"range": Letter.RANGE.format_id(leased.range), "decisions": decisions}
    )

    assert failed
    assert message.splitlines()[1:] == describe_second_create(decisions[1])
    assert list_changes(settings) == before


@parametrize_twin_creates()
@pytest.mark.parametrize("terms", [[("journal", "book of entries")]])
def test_revise_with_one_entity_created_twice_names_the_other_decision(
    tmp_path: Path,
    contents: dict[str, str],
    names: list[str],
    label: str,
    description: str,
    terms: list[tuple[str, str]],
) -> None:
    """
    Arrange: a finished range whose two items match one entity.
    Act: call revise with a create for each item, both with the same label and description.
    Assert: the error names the decision that creates the entity and gives no entity id, and nothing is stored.
    """
    settings, leased, items = mark_two_items(tmp_path, contents, names)
    [entity] = create_entities(settings.get_engine(), terms)
    run_tool(settings, resolve, leased.range, [build_match(item, entity) for item in items])
    run_tool(settings, commit, leased.range)
    decisions = build_twin_creates(items, label, description)
    before = list_changes(settings)

    failed, _, message = call_tool(settings, "revise", {"decisions": decisions})

    assert failed
    assert message.splitlines()[1:] == describe_second_create(decisions[1])
    assert list_changes(settings) == before
