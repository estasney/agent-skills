import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue

from agent_skills_mcp.atlas import log
from agent_skills_mcp.atlas.decisions import Created, New
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.mcp import (
    commit_range,
    edit_entity,
    get_entities,
    get_mentions,
    lease_range,
    list_inventory,
    mark_range,
    merge_entities,
    resolve_range,
    search_entities,
)
from agent_skills_mcp.atlas.records import Change, StringValue, build_server_agent, build_worker_agent
from agent_skills_mcp.atlas.statements import find_subjects
from agent_skills_mcp.atlas.vocabulary import Start
from agent_skills_mcp.problems import format_value
from tests.replies import join_text

from .reads import read_history, rebuild, write_edits
from .tools import build_environment_server, call_store, open_store, run_tool


def create_database(folder: Path) -> Path:
    database = folder / "atlas.sqlite3"
    open_store(database, base="urn:test:")
    return database


def create_entity(database: Path, label: str, description: str, aliases: list[str]) -> str:
    store = open_store(database)
    [entity] = write_edits(store, build_server_agent(), [Create(label=label, description=description, aliases=aliases)])
    return entity


def list_changes(database: Path) -> list[Change]:
    store = open_store(database)
    return call_store(store, log.list_changes)


def list_descriptions(database: Path, entity: str) -> list[str | None]:
    store = open_store(database)
    return [step.description for step in call_store(store, read_history, entity)]


def survey_file(tmp_path: Path, name: str, text: str) -> tuple[Path, str]:
    database, location = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    location.mkdir()
    (location / name).write_text(text, encoding="utf-8")
    run_tool(database, list_inventory, str(location))
    store = open_store(database)
    [file] = call_store(store, find_subjects, Start.PATH, StringValue(value=name))
    return database, file


def create_marked_entities(database: Path, names: dict[str, str]) -> list[str]:
    leased = run_tool(database, lease_range)
    items = run_tool(database, mark_range, leased.range, [f"text={name}" for name in names])
    run_tool(database, commit_range, leased.range)
    decided = run_tool(
        database,
        resolve_range,
        leased.range,
        [
            Created(create=New(item=item.id, label=name, description=description))
            for item, (name, description) in zip(items, names.items(), strict=True)
        ],
    )
    run_tool(database, commit_range, leased.range)
    return [each.entity for each in decided.decided]


def call_tool(name: str, arguments: dict[str, JsonValue]) -> tuple[bool, JsonValue, str]:
    async def run() -> tuple[bool, JsonValue, str]:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool(name, arguments, raise_on_error=False)
            said = join_text(result.content)
            return result.is_error, result.structured_content, said

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("entities", "tool", "arguments", "expected"),
    [
        pytest.param(
            [("ledger", "table of postings", ["ledger_tbl"]), ("general ledger", "posting table", ["gl"])],
            "merge_entities",
            {"entities": ["Q4", "Q3"]},
            {
                "id": "Q3",
                "label": "ledger",
                "description": "table of postings",
                "aliases": ["general ledger", "gl", "ledger_tbl"],
            },
            id="merge-keeps-the-lower-id",
        ),
        pytest.param(
            [("account", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q3", "description": "table of customer accounts in billing"},
            {
                "id": "Q3",
                "label": "account",
                "description": "table of customer accounts in billing",
                "aliases": ["acct"],
            },
            id="edit-description",
        ),
        pytest.param(
            [("cust_acct", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q3", "label": "customer account"},
            {
                "id": "Q3",
                "label": "customer account",
                "description": "table of accounts",
                "aliases": ["acct", "cust_acct"],
            },
            id="edit-label-keeps-the-old-one-as-alias",
        ),
        pytest.param(
            [("account", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q3", "aliases": ["ACCT", "account", "acct"]},
            {"id": "Q3", "label": "account", "description": "table of accounts", "aliases": ["ACCT", "acct"]},
            id="edit-aliases-adds",
        ),
        pytest.param(
            [("account", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q3", "label": "acct"},
            {"id": "Q3", "label": "acct", "description": "table of accounts", "aliases": ["account", "acct"]},
            id="edit-label-to-an-alias-removes-nothing",
        ),
    ],
)
def test_correction_replies_with_the_resulting_entity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entities: list[tuple[str, str, list[str]]],
    tool: str,
    arguments: dict[str, JsonValue],
    expected: dict[str, JsonValue],
) -> None:
    """
    Arrange: entities with a label, a description and aliases.
    Act: call merge_entities or edit_entity on the server.
    Assert: the reply is the resulting entity in the shape of get_entities, and the last change is the worker's.
    """
    database = create_database(tmp_path)
    for each in entities:
        create_entity(database, *each)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool(tool, arguments)

    assert not failed
    assert result == expected
    assert list_changes(database)[-1].agent == build_worker_agent()


@pytest.mark.parametrize(
    ("text", "names"),
    [
        (
            "ledger postings journal\n",
            {"ledger": "table of postings", "postings": "posting table", "journal": "book of postings"},
        )
    ],
)
@pytest.mark.parametrize("file", ["f.txt"])
def test_merge_chain_moves_every_mention_to_the_lowest_id(
    tmp_path: Path, text: str, names: dict[str, str], file: str
) -> None:
    """
    Arrange: three entities with a mention each, the highest merged into the middle one.
    Act: merge the middle one into the lowest, named by the id that was merged first.
    Assert: the lowest id has every mention and name, and each merged id leads to it.
    """
    database, _ = survey_file(tmp_path, file, text)
    lowest, middle, highest = create_marked_entities(database, names)
    run_tool(database, merge_entities, [highest, middle])

    result = run_tool(database, merge_entities, [highest, lowest])

    assert (result.id, result.label, result.redirected_from) == (lowest, next(iter(names)), None)
    assert {result.label, *result.aliases} == set(names)
    assert {each.quote for each in run_tool(database, get_mentions, [lowest])} == set(names)
    assert [(each.id, each.redirected_from) for each in run_tool(database, get_entities, [middle, highest])] == [
        (lowest, middle),
        (lowest, highest),
    ]


def parametrize_merges() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("entities", "rewrite", "merges", "current"),
        [
            pytest.param(
                [("ledger", "table of postings"), ("journal", "posting table")],
                "postings by day",
                [(0, 1)],
                "table of postings",
                id="one-merge",
            ),
            pytest.param(
                [("ledger", "table of postings"), ("journal", "posting table"), ("gl", "general ledger")],
                "ledger of the group",
                [(1, 2), (0, 1)],
                "table of postings",
                id="chain",
            ),
        ],
    )


def create_rewritten_entities(folder: Path, entities: list[tuple[str, str]], rewrite: str) -> tuple[Path, list[str]]:
    database = create_database(folder)
    ids = [create_entity(database, *each, []) for each in entities]
    run_tool(database, edit_entity, ids[-1], description=rewrite)
    return database, ids


@parametrize_merges()
def test_merge_keeps_every_description_on_the_kept_entity(
    tmp_path: Path, entities: list[tuple[str, str]], rewrite: str, merges: list[tuple[int, int]], current: str
) -> None:
    """
    Arrange: entities with a description each, and the description of the highest one rewritten.
    Act: merge them in order.
    Assert: the kept entity has its own description, and its history holds every description any of them had.
    """
    database, ids = create_rewritten_entities(tmp_path, entities, rewrite)

    for one, other in merges:
        run_tool(database, merge_entities, [ids[one], ids[other]])

    held = list_descriptions(database, ids[0])
    assert held[-1] == run_tool(database, get_entities, [ids[0]])[0].description == current
    assert set(held) == {rewrite, *(description for _, description in entities)}


@parametrize_merges()
def test_a_rebuild_after_merges_gives_the_same_descriptions(
    tmp_path: Path, entities: list[tuple[str, str]], rewrite: str, merges: list[tuple[int, int]], current: str
) -> None:
    """
    Arrange: entities with a description each, one of them rewritten, merged in order.
    Act: rebuild the tables from the change log.
    Assert: the history of the kept entity is as before, and ends with its own description.
    """
    database, ids = create_rewritten_entities(tmp_path, entities, rewrite)
    for one, other in merges:
        run_tool(database, merge_entities, [ids[one], ids[other]])
    held = list_descriptions(database, ids[0])

    rebuild(open_store(database))

    assert list_descriptions(database, ids[0]) == held
    assert held[-1] == current


@pytest.mark.parametrize(
    ("first", "second", "description"),
    [(("ledger", "table of postings"), ("journal", "posting table"), "database table of postings")],
)
def test_edit_of_a_merged_id_changes_the_kept_entity(
    tmp_path: Path, first: tuple[str, str], second: tuple[str, str], description: str
) -> None:
    """
    Arrange: two entities, merged.
    Act: edit the description of the merged id.
    Assert: the kept entity has the new description, and the reply says which id was sent.
    """
    database = create_database(tmp_path)
    kept, gone = create_entity(database, *first, []), create_entity(database, *second, [])
    run_tool(database, merge_entities, [kept, gone])

    result = run_tool(database, edit_entity, gone, description=description)

    assert (result.id, result.redirected_from, result.description) == (kept, gone, description)
    assert run_tool(database, get_entities, [kept])[0].description == description


@pytest.mark.parametrize(
    ("label", "description", "new_label", "new_description"),
    [("cust_acct", "table of accounts", "customer account", "table of customer accounts")],
)
def test_edit_keeps_old_values(
    tmp_path: Path, label: str, description: str, new_label: str, new_description: str
) -> None:
    """
    Arrange: an entity.
    Act: edit its label and description.
    Assert: the old label still finds it, and its history holds both descriptions.
    """
    database = create_database(tmp_path)
    entity = create_entity(database, label, description, [])

    run_tool(database, edit_entity, entity, label=new_label, description=new_description)

    assert [(each.id, each.match) for each in run_tool(database, search_entities, label)] == [(entity, label)]
    assert list_descriptions(database, entity) == [description, new_description]


@pytest.mark.parametrize(("name", "text", "aliases"), [("orders.sql", "select 1;\n", ["orders script"])])
def test_inventory_file_takes_aliases(tmp_path: Path, name: str, text: str, aliases: list[str]) -> None:
    """
    Arrange: a file in the inventory.
    Act: edit it with new aliases only.
    Assert: it has its name and the new aliases, with its label and description unchanged.
    """
    database, file = survey_file(tmp_path, name, text)
    [before] = run_tool(database, get_entities, [file])

    result = run_tool(database, edit_entity, file, aliases=aliases)

    assert result == before.model_copy(update={"aliases": sorted([name, *aliases])})


@pytest.mark.parametrize(
    ("label", "description", "new_label", "new_description", "aliases"),
    [("cust_acct", "table of accounts", "customer account", "table of customer accounts", ["a", "b", "c", "d"])],
)
def test_parallel_edits_all_stay(
    tmp_path: Path, label: str, description: str, new_label: str, new_description: str, aliases: list[str]
) -> None:
    """
    Arrange: an entity.
    Act: edit its label, its description and its aliases at the same time, each alias in its own call.
    Assert: every edit is in the result, and none undid another.
    """
    database = create_database(tmp_path)
    entity = create_entity(database, label, description, [])

    with ThreadPoolExecutor(len(aliases) + 2) as pool:
        for done in [
            pool.submit(partial(run_tool, database, edit_entity), entity, label=new_label),
            pool.submit(partial(run_tool, database, edit_entity), entity, description=new_description),
            *(pool.submit(partial(run_tool, database, edit_entity), entity, aliases=[alias]) for alias in aliases),
        ]:
            done.result()

    [result] = run_tool(database, get_entities, [entity])
    assert (result.label, result.description) == (new_label, new_description)
    assert result.aliases == sorted([*aliases, label])


@pytest.mark.parametrize(("name", "text"), [("orders.sql", "select 1;\n")])
@pytest.mark.parametrize(
    "entities", [[("ledger", "table of postings", list[str]()), ("ledger", "paper book", list[str]())]]
)
@pytest.mark.parametrize(
    ("tool", "arguments", "lines"),
    [
        pytest.param(
            "merge_entities",
            {"entities": ["Q1", "Q999"]},
            [
                '- entities[0] is "Q1". Q1 is a built-in class or property. It cannot be matched, merged '
                "or edited. Use the id of an entity that is not built-in or removed.",
                '- entities[1] is "Q999". Q999 is not an entity in the database. Use the id of an entity '
                "such as a result of search_entities.",
            ],
            id="merge-built-in-and-unknown",
        ),
        pytest.param(
            "merge_entities",
            {"entities": ["Q4", "Q5"]},
            [
                '- entities[0] is "Q4". Q4 is a file or directory in the inventory and cannot be merged. A '
                "merge says that entities are the same thing. A link from a thing to the file that defines "
                "it is not supported. Use the id of an entity that is not a file or directory in the "
                "inventory.",
            ],
            id="merge-inventory-file",
        ),
        pytest.param(
            "merge_entities",
            {"entities": ["Q5", "Q5"]},
            ['- entities is ["Q5", "Q5"]. Every id in the list leads to Q5. Use ids of different entities.'],
            id="merge-one-id-twice",
        ),
        pytest.param(
            "merge_entities",
            {"entities": ["Q5"]},
            [
                '- entities is ["Q5"]. List should have at least 2 items after validation, not 1. Use a '
                "list with at least 2 items where each item is a string matching ^Q[1-9][0-9]*$."
            ],
            id="merge-one-id",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q5"},
            [
                '- arguments is {"entity": "Q5"}. An edit needs a label, a description or aliases. Use at '
                "least one of label, description and aliases."
            ],
            id="edit-nothing",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q5", "aliases": []},
            [
                '- arguments is {"entity": "Q5", "aliases": []}. An edit needs a label, a description or '
                "aliases. Use at least one of label, description and aliases."
            ],
            id="edit-with-no-aliases",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q6", "description": "Table of  postings"},
            [
                '- description is "Table of  postings". Q5 already has this label and description. Use a '
                "label or description that tells the entity apart from Q5. Or use merge_entities when it "
                "is the same thing as Q5."
            ],
            id="edit-into-a-duplicate",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q2", "label": "folder"},
            [
                '- entity is "Q2". Q2 is a built-in class or property. It cannot be matched, merged or '
                "edited. Use the id of an entity that is not built-in or removed."
            ],
            id="edit-built-in",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q999", "label": "folder"},
            [
                '- entity is "Q999". Q999 is not an entity in the database. Use the id of an entity such '
                "as a result of search_entities."
            ],
            id="edit-unknown",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q4", "description": "orders", "aliases": ["orders"]},
            [
                '- entity is "Q4". Q4 is a file or directory in the inventory. Its label is its path. Its '
                "label and description cannot be edited. Use only new aliases for this entity or the id of "
                "another entity."
            ],
            id="edit-inventory-description",
        ),
    ],
)
def test_refused_correction_says_why_and_changes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    text: str,
    entities: list[tuple[str, str, list[str]]],
    tool: str,
    arguments: dict[str, JsonValue],
    lines: list[str],
) -> None:
    """
    Arrange: a surveyed folder (Q3) with one file (Q4), and two entities (Q5, Q6) that share a label.
    Act: send a merge or an edit that cannot be done.
    Assert: the error has one plain line per problem, and the change log is unchanged.
    """
    database, _ = survey_file(tmp_path, name, text)
    for each in entities:
        create_entity(database, *each)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    before = list_changes(database)

    failed, _, message = call_tool(tool, arguments)

    assert failed
    assert message.splitlines()[1:] == lines
    assert list_changes(database) == before


@pytest.mark.parametrize(
    ("first", "second", "said"),
    [(("ledger", "table of postings"), ("journal", "posting table"), "Every id in the list leads to Q3")],
)
def test_merge_of_a_merged_pair_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: tuple[str, str], second: tuple[str, str], said: str
) -> None:
    """
    Arrange: two entities, merged.
    Act: merge the same two ids again.
    Assert: the call is refused because both ids lead to one entity.
    """
    database = create_database(tmp_path)
    kept, gone = create_entity(database, *first, []), create_entity(database, *second, [])
    run_tool(database, merge_entities, [kept, gone])
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("merge_entities", {"entities": [gone, kept]})

    assert failed
    assert said in message


@pytest.mark.parametrize(("name", "text", "description"), [("orders.sql", "select 1;\n", "file in the inventory")])
@pytest.mark.parametrize("rewrite", ["script that reads orders"])
def test_survey_refused_by_a_duplicate_names_the_path_and_the_way_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str, description: str, rewrite: str
) -> None:
    """
    Arrange: a folder with one file, and an entity that has the file's path and the inventory's description.
    Act: call inventory_list on the folder, then edit the entity as the error says and call it again.
    Assert: the first call names the location, the entity and the path, and stores nothing. The second call succeeds.
    """
    database, location = create_database(tmp_path), tmp_path / "repo"
    location.mkdir()
    (location / name).write_text(text, encoding="utf-8")
    label = str(location / name)
    entity = create_entity(database, label, description, [])
    before = list_changes(database)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("inventory_list", {"location": str(location)})
    unchanged = list_changes(database)
    run_tool(database, edit_entity, entity, description=rewrite)
    failed_again, _, _ = call_tool("inventory_list", {"location": str(location)})

    assert failed
    assert message.splitlines()[1:] == [
        f"- location is {format_value(str(location))}. {entity} already has the label {format_value(label)} and the "
        f'description "{description}", which the inventory gives to that path. Use this location again after '
        f"edit_entity gives {entity} another label or description. Or use a location without that path."
    ]
    assert unchanged == before
    assert not failed_again


@pytest.mark.parametrize(
    ("label", "description", "alias"),
    [("ledger", "table of postings", "gl")],
)
def test_merge_into_the_terms_of_a_third_entity_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str, description: str, alias: str
) -> None:
    """
    Arrange: an entity with a label only, one with a description only, and a third with that label and description.
    Act: merge the first two on the server.
    Assert: the error names the entities sent and the third entity, and nothing is stored.
    """
    database = create_database(tmp_path)
    store = open_store(database)
    first, second, third = write_edits(
        store,
        build_server_agent(),
        [
            Create(label=label),
            Create(description=description, aliases=[alias]),
            Create(label=label, description=description),
        ],
    )
    before = list_changes(database)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("merge_entities", {"entities": [first, second]})

    assert failed
    assert message.splitlines()[1:] == [
        f'- entities is ["{first}", "{second}"]. {third} already has the label "{label}" and the '
        f'description "{description}", which the merged entity would get. Use these entities again after '
        f"edit_entity gives {third} another label or description."
    ]
    assert list_changes(database) == before
