from pathlib import Path

import pytest

from agent_skills_mcp.atlas.models.changes import Absorbed
from agent_skills_mcp.atlas.tools.entities import get_entities, get_mentions, merge_entities
from agent_skills_mcp.atlas.tools.extraction import commit, mark, resolve

from .files import survey_files
from .ranges import build_create, lease_next_range
from .reads import list_changes, list_rows
from .tools import call_store, call_tool, open_store, run_tool
from .writes import create_entities


def dump_tables(database: Path) -> dict[str, list[tuple[object, ...]]]:
    store = open_store(database)
    return call_store(store, list_rows)


def create_mentioned_entities(folder: Path, names: list[str], description: str) -> tuple[Path, list[int]]:
    database, _ = survey_files(folder, {"names.txt": " ".join(names)})
    leased = lease_next_range(database)
    items = run_tool(database, mark, leased.range, [f"text={name}" for name in names]).result
    run_tool(database, commit, leased.range)
    decided = run_tool(
        database,
        resolve,
        leased.range,
        [build_create(item.id, name, f"{description} {name}") for item, name in zip(items, names, strict=True)],
    )
    run_tool(database, commit, leased.range)
    return database, [each.entity for each in decided.decided]


def parametrize_picks() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("names", "description", "picked"),
        [
            pytest.param(["ledger", "journal", "postings"], "book named", [2, 0, 1], id="three"),
            pytest.param(["ledger", "journal", "postings", "gl", "book"], "book named", [4, 1, 3, 0, 2], id="five"),
            pytest.param(["ledger", "journal", "postings"], "book named", [1, 2, 1, 0, 1], id="repeated-id"),
        ],
    )


@parametrize_picks()
def test_merge_moves_everything_to_the_lowest_id(
    tmp_path: Path, names: list[str], description: str, picked: list[int]
) -> None:
    """
    Arrange: a finished file with an entity and a mention for each name.
    Act: merge all the entities in one call, in any order and with an id repeated.
    Assert: the lowest id has every name and mention, its own label and description stay, and every other id leads to
    it.
    """
    database, ids = create_mentioned_entities(tmp_path, names, description)

    result = run_tool(database, merge_entities, [ids[index] for index in picked])

    assert (result.id, result.label, result.description) == (ids[0], names[0], f"{description} {names[0]}")
    assert result.aliases == sorted(names[1:])
    assert sorted(each.quote for each in run_tool(database, get_mentions, [ids[0]]).result) == sorted(names)
    assert [(each.id, each.redirected_from) for each in run_tool(database, get_entities, ids[1:]).result] == [
        (ids[0], each) for each in ids[1:]
    ]


@pytest.mark.parametrize("count", [100])
@pytest.mark.parametrize(("sent", "kept"), [([98, 8, 7], 7), ([98, 8], 8)])
def test_merge_keeps_the_lowest_number(tmp_path: Path, count: int, sent: list[int], kept: int) -> None:
    """
    Arrange: entities whose ids have one, two and three digits.
    Act: merge some of them.
    Assert: the id with the lowest number is kept, which is not the first one as text.
    """
    database = tmp_path / "atlas.sqlite3"
    create_entities(open_store(database), [(f"{index}", f"{index}") for index in range(count)])

    assert run_tool(database, merge_entities, sent).id == kept


@pytest.mark.parametrize(("names", "description"), [(["ledger", "journal", "postings", "gl"], "book named")])
def test_a_kept_entity_merged_again_leads_every_id_to_the_last_one(
    tmp_path: Path, names: list[str], description: str
) -> None:
    """
    Arrange: a merge of every entity but the oldest.
    Act: merge the kept one into the oldest.
    Assert: every id leads to the oldest, which has every mention.
    """
    database, ids = create_mentioned_entities(tmp_path, names, description)
    merged = run_tool(database, merge_entities, ids[1:])

    run_tool(database, merge_entities, [merged.id, ids[0]])

    assert {each.id for each in run_tool(database, get_entities, ids).result} == {ids[0]}
    assert sorted(each.quote for each in run_tool(database, get_mentions, [ids[0]]).result) == sorted(names)


@pytest.mark.parametrize(("names", "description"), [(["ledger", "journal", "postings"], "book named")])
def test_merge_records_what_the_kept_entity_takes_from_each_other_one(
    tmp_path: Path, names: list[str], description: str
) -> None:
    """
    Arrange: a finished file with an entity and a mention for each name.
    Act: merge the entities.
    Assert: the kept entity has one new change for each other one, with its id, its names and its items.
    """
    database, ids = create_mentioned_entities(tmp_path, names, description)
    items = {each.entity: each.item for each in run_tool(database, get_mentions, ids).result}
    known = len(list_changes(database))

    run_tool(database, merge_entities, ids)

    assert [(each.entity, each.body) for each in list_changes(database)[known:]] == [
        (ids[0], Absorbed(entity=entity, names=[name], items=[items[entity]]))
        for entity, name in list(zip(ids, names, strict=True))[1:]
    ]


@pytest.mark.parametrize("name", ["orders.sql"])
@pytest.mark.parametrize(
    "entities",
    [[("ledger", "table"), ("journal", "book"), ("gl", "list")]],
)
@pytest.mark.parametrize(
    ("sent", "refused"),
    [
        pytest.param(["Q3", "Q2", "Q4", "Q999", "Q5"], {1: "Q2", 3: "Q999"}, id="file-and-unknown"),
        pytest.param(["Q3", "Q4", "Q5", "Q1", "Q1"], {3: "Q1", 4: "Q1"}, id="folder-twice"),
    ],
)
def test_a_refused_merge_names_each_bad_id_and_changes_no_table(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    entities: list[tuple[str, str]],
    sent: list[str],
    refused: dict[int, str],
) -> None:
    """
    Arrange: a surveyed folder (Q1) with one file (Q2), and three entities (Q3, Q4, Q5).
    Act: merge five ids, two of which cannot be merged.
    Assert: the error has one line for each bad id with its place in the list, and every table is as it was.
    """
    database, _ = survey_files(tmp_path, {name: name})
    create_entities(open_store(database), entities)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    before = dump_tables(database)

    failed, _, message = call_tool("merge_entities", {"entities": [*sent]})

    assert failed
    lines = message.splitlines()[1:]
    assert len(lines) == len(refused)
    for line, (index, entity) in zip(lines, refused.items(), strict=True):
        assert line.startswith(f"- entities[{index}]")
        assert entity in line
    assert dump_tables(database) == before
