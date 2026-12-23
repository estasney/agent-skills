from pathlib import Path

import pytest
from sqlalchemy import Connection, delete
from sqlalchemy.orm import DeclarativeBase

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.decisions import Created, New
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.ids import ensure_reference
from agent_skills_mcp.atlas.mcp import (
    commit_range,
    get_entities,
    get_mentions,
    lease_range,
    mark_range,
    merge_entities,
    resolve_range,
)
from agent_skills_mcp.atlas.records import Body, Claim, StringValue, build_server_agent
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.vocabulary import Start

from .files import survey_files
from .reads import list_rows, read_history, select_changes
from .tools import call_store, call_tool, open_store, run_tool
from .writes import apply_edits, rebuild, write_edits


def dump_tables(database: Path) -> dict[str, list[tuple[object, ...]]]:
    store = open_store(database)
    return call_store(store, list_rows)


def rebuild_tables(database: Path) -> None:
    store = open_store(database)
    rebuild(store)


def list_new_bodies(database: Path, known: int) -> list[tuple[str, Body]]:
    store = open_store(database)
    return [(each.entity, each.body) for each in call_store(store, select_changes)[known:]]


def add_claim(connection: Connection, entity: Create, path: str, material: str) -> Create:
    reference = ensure_reference(connection, build_server_agent(), material)
    claim = Claim(property=Start.PATH, value=StringValue(value=path), references=frozenset({reference}))
    return entity.model_copy(update={"claims": [claim]})


def create_mentioned_entities(folder: Path, names: list[str], description: str) -> tuple[Path, list[str]]:
    database, _ = survey_files(folder, {"names.txt": " ".join(names)})
    leased = run_tool(database, lease_range)
    items = run_tool(database, mark_range, leased.range, [f"text={name}" for name in names])
    run_tool(database, commit_range, leased.range)
    decided = run_tool(
        database,
        resolve_range,
        leased.range,
        [
            Created(create=New(item=item.id, label=name, description=f"{description} {name}"))
            for item, name in zip(items, names, strict=True)
        ],
    )
    run_tool(database, commit_range, leased.range)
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
    Assert: the lowest id has every name, mention and description, its own label and description stay current, and
    every other id leads to it.
    """
    database, ids = create_mentioned_entities(tmp_path, names, description)

    result = run_tool(database, merge_entities, [ids[index] for index in picked])

    assert (result.id, result.label, result.description) == (ids[0], names[0], f"{description} {names[0]}")
    assert result.aliases == sorted(names[1:])
    assert sorted(each.quote for each in run_tool(database, get_mentions, [ids[0]])) == sorted(names)
    assert [(each.id, each.redirected_from) for each in run_tool(database, get_entities, ids[1:])] == [
        (ids[0], each) for each in ids[1:]
    ]
    history = [step.description for step in call_store(open_store(database), read_history, ids[0])]
    assert set(history) == {f"{description} {name}" for name in names}


@parametrize_picks()
def test_a_rebuild_after_a_merge_of_many_gives_the_same_tables(
    tmp_path: Path, names: list[str], description: str, picked: list[int]
) -> None:
    """
    Arrange: a finished file with an entity and a mention for each name, and all the entities merged in one call.
    Act: rebuild the tables from the change log.
    Assert: every table is as before.
    """
    database, ids = create_mentioned_entities(tmp_path, names, description)
    run_tool(database, merge_entities, [ids[index] for index in picked])
    before = dump_tables(database)

    rebuild_tables(database)

    assert dump_tables(database) == before


@pytest.mark.parametrize(
    "tables",
    [
        [orm.CurrentReference, orm.Current],
        [orm.CurrentReference],
        [orm.History],
        [orm.Label],
        [orm.LabelHistory],
        [orm.Description],
        [orm.DescriptionHistory],
        [orm.Alias],
        [orm.Redirect],
        [orm.EntityMention],
        [orm.Term],
        [orm.TermName],
        [orm.TermWords],
        [orm.TermGrams],
        [orm.TrigramName],
        [orm.Trigram],
    ],
)
@pytest.mark.parametrize(("names", "description"), [(["ledger", "journal", "postings"], "book named")])
def test_a_rebuild_fills_each_derived_table(
    tmp_path: Path, names: list[str], description: str, tables: list[type[DeclarativeBase]]
) -> None:
    """
    Arrange: a finished file whose entities are merged, and one derived table that is then emptied, after the rows that point at it.
    Act: rebuild the tables from the change log.
    Assert: the emptied table had rows, and every table is as before it was emptied.
    """
    database, ids = create_mentioned_entities(tmp_path, names, description)
    run_tool(database, merge_entities, ids)
    before = dump_tables(database)
    with open_store(database).begin() as connection:
        for table in tables:
            connection.execute(delete(table))
    emptied = dump_tables(database)

    rebuild_tables(database)

    assert all(before[table.__tablename__] for table in tables)
    assert not any(emptied[table.__tablename__] for table in tables)
    assert dump_tables(database) == before


@pytest.mark.parametrize("count", [100])
@pytest.mark.parametrize(("sent", "kept"), [(["Q100", "Q10", "Q9"], "Q9"), (["Q100", "Q10"], "Q10")])
def test_merge_keeps_the_lowest_number(tmp_path: Path, count: int, sent: list[str], kept: str) -> None:
    """
    Arrange: entities whose ids have one, two and three digits.
    Act: merge some of them.
    Assert: the id with the lowest number is kept, which is not the first one as text.
    """
    database = tmp_path / "atlas.sqlite3"
    write_edits(
        open_store(database, base="urn:test:"),
        build_server_agent(),
        [Create(label=f"{index}", description=f"{index}") for index in range(count)],
    )

    assert run_tool(database, merge_entities, sent).id == kept


@pytest.mark.parametrize(
    ("entities", "label", "description", "aliases"),
    [
        pytest.param(
            [
                Create(aliases=["gl"]),
                Create(description="table of postings", aliases=["book"]),
                Create(label="ledger", aliases=["journal"]),
            ],
            "ledger",
            "table of postings",
            ["book", "gl", "journal"],
            id="one-has-each",
        ),
        pytest.param(
            [
                Create(aliases=["gl"]),
                Create(label="ledger", description="table of postings"),
                Create(label="journal", description="book of postings"),
            ],
            "ledger",
            "table of postings",
            ["gl", "journal"],
            id="lowest-id-wins",
        ),
    ],
)
def test_merge_fills_a_missing_label_and_description(
    tmp_path: Path, entities: list[Create], label: str, description: str, aliases: list[str]
) -> None:
    """
    Arrange: a lowest entity with aliases only, and others that have a label or a description.
    Act: merge them.
    Assert: the kept entity takes the first label and the first description in the order of the ids.
    """
    database = tmp_path / "atlas.sqlite3"
    ids = write_edits(open_store(database, base="urn:test:"), build_server_agent(), entities)

    result = run_tool(database, merge_entities, ids)

    assert (result.id, result.label, result.description, result.aliases) == (ids[0], label, description, aliases)


@pytest.mark.parametrize(
    "entities",
    [
        [
            Create(label="ledger"),
            Create(description="table of postings", aliases=["gl"]),
            Create(label="journal", description="book"),
        ]
    ],
)
@pytest.mark.parametrize("other", [Create(label="ledger", description="table of postings")])
def test_merge_checks_only_the_final_label_and_description(
    tmp_path: Path, entities: list[Create], other: Create
) -> None:
    """
    Arrange: entities whose merge gives the label and description of another entity.
    Act: merge them with that entity in the same call.
    Assert: the merge is accepted, because the other entity is part of it.
    """
    database = tmp_path / "atlas.sqlite3"
    ids = write_edits(open_store(database, base="urn:test:"), build_server_agent(), [*entities, other])

    result = run_tool(database, merge_entities, ids)

    assert (result.id, result.label, result.description) == (ids[0], other.label, other.description)


@pytest.mark.parametrize(
    "entities",
    [
        [
            Create(label="ledger", description="table"),
            Create(label="journal", description="book"),
            Create(label="postings", description="list"),
        ]
    ],
)
@pytest.mark.parametrize(
    ("paths", "materials"),
    [
        pytest.param(["b", "a", "a"], ["file:///1", "file:///2", "file:///3"], id="two-merged-share-it"),
        pytest.param(["a", "a", "a"], ["file:///1", "file:///2", "file:///3"], id="all-share-it"),
        pytest.param(["a", "a", "a"], ["file:///1", "file:///1", "file:///1"], id="same-reference"),
    ],
)
def test_merge_joins_the_references_of_an_equal_statement(
    tmp_path: Path, entities: list[Create], paths: list[str], materials: list[str]
) -> None:
    """
    Arrange: entities with a statement each, some of them equal, from the same or from different references.
    Act: merge them.
    Assert: the kept entity has each statement once, with every reference that any of them had.
    """
    database = tmp_path / "atlas.sqlite3"
    store = open_store(database, base="urn:test:")
    with store.begin() as connection:
        edits = [
            add_claim(connection, entity, path, material)
            for entity, path, material in zip(entities, paths, materials, strict=True)
        ]
        ids = apply_edits(connection, build_server_agent(), edits)
    expected = {
        path: frozenset(
            reference
            for edit, held in zip(edits, paths, strict=True)
            if held == path
            for claim in edit.claims
            for reference in claim.references
        )
        for path in paths
    }

    run_tool(database, merge_entities, ids)

    store = open_store(database)
    found = call_store(store, list_statements, ids[0])
    assert len(found) == len(expected)
    assert {each.value: each.references for each in found} == {
        StringValue(value=path): references for path, references in expected.items()
    }


@pytest.mark.parametrize(("names", "description"), [(["ledger", "journal", "postings", "gl"], "book named")])
def test_a_kept_entity_merged_again_leads_every_id_to_the_last_one(
    tmp_path: Path, names: list[str], description: str
) -> None:
    """
    Arrange: a merge of every entity but the oldest.
    Act: merge the kept one into the oldest, then rebuild from the change log.
    Assert: every id leads to the oldest, which has every mention, before and after the rebuild.
    """
    database, ids = create_mentioned_entities(tmp_path, names, description)
    merged = run_tool(database, merge_entities, ids[1:])

    run_tool(database, merge_entities, [merged.id, ids[0]])

    before = run_tool(database, get_entities, ids)
    rebuild_tables(database)
    assert {each.id for each in before} == {ids[0]}
    assert run_tool(database, get_entities, ids) == before
    assert sorted(each.quote for each in run_tool(database, get_mentions, [ids[0]])) == sorted(names)


@pytest.mark.parametrize(
    ("entities", "expected"),
    [
        (
            [
                Create(label="ledger", description="table", aliases=["gl"]),
                Create(label="journal", description="book", aliases=["gl", "jrnl"]),
            ],
            [
                (
                    1,
                    Body(set_label=True, set_description=True, aliases_removed=["gl", "jrnl"], redirect="Q3"),
                ),
                (0, Body(label="ledger", description="table", aliases_added=["journal", "jrnl"])),
                (0, Body(description="book", set_description=True)),
                (0, Body(description="table", set_description=True)),
            ],
        )
    ],
)
def test_merge_logs_one_change_per_merged_id_then_the_gain_then_the_descriptions(
    tmp_path: Path, entities: list[Create], expected: list[tuple[int, Body]]
) -> None:
    """
    Arrange: two entities.
    Act: merge them.
    Assert: the change log has the redirect, what the kept entity gains, the other description and its own again.
    """
    database = tmp_path / "atlas.sqlite3"
    ids = write_edits(open_store(database, base="urn:test:"), build_server_agent(), entities)
    store = open_store(database)
    known = len(call_store(store, select_changes))

    run_tool(database, merge_entities, ids)

    assert list_new_bodies(database, known) == [(ids[index], body) for index, body in expected]


@pytest.mark.parametrize("name", ["orders.sql"])
@pytest.mark.parametrize(
    "entities",
    [
        [
            Create(label="ledger", description="table"),
            Create(label="journal", description="book"),
            Create(label="gl", description="list"),
        ]
    ],
)
@pytest.mark.parametrize(
    ("sent", "refused"),
    [
        pytest.param(["Q5", "Q4", "Q6", "Q999", "Q7"], {1: "Q4", 3: "Q999"}, id="file-and-unknown"),
        pytest.param(["Q5", "Q6", "Q7", "Q3", "Q1"], {3: "Q3", 4: "Q1"}, id="folder-and-built-in"),
    ],
)
def test_a_refused_merge_names_each_bad_id_and_changes_no_table(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    entities: list[Create],
    sent: list[str],
    refused: dict[int, str],
) -> None:
    """
    Arrange: a surveyed folder (Q3) with one file (Q4), and three entities (Q5, Q6, Q7).
    Act: merge five ids, two of which cannot be merged.
    Assert: the error has one line for each bad id with its place in the list, and every table is as it was.
    """
    database, _ = survey_files(tmp_path, {name: name})
    write_edits(open_store(database, base="urn:test:"), build_server_agent(), entities)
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
