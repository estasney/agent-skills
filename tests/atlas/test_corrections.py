from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest
from pydantic import JsonValue

from agent_skills_mcp.atlas.models.changes import Created, Described, build_worker_agent
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.tools.entities import (
    edit_entity,
    get_entities,
    get_mentions,
    merge_entities,
    search_entities,
)
from agent_skills_mcp.atlas.tools.extraction import commit, mark, resolve
from agent_skills_mcp.problems import format_value

from .files import create_location, survey_files
from .ranges import build_create, lease_next_range
from .reads import find_inventoried, list_changes, read_history
from .tools import call_store, call_tool, find_database, open_store, run_tool
from .writes import create_entity, create_store


def list_descriptions(database: Path, entity: int) -> list[str]:
    found: list[str] = []
    for each in call_store(open_store(database), read_history, entity):
        match each:
            case Created(description=description) | Described(after=description):
                found.append(description)
            case _:
                pass
    return found


def create_marked_entities(database: Path, names: dict[str, str]) -> list[int]:
    leased = lease_next_range(database)
    items = run_tool(database, mark, leased.range, [f"text={name}" for name in names]).result
    run_tool(database, commit, leased.range)
    decided = run_tool(
        database,
        resolve,
        leased.range,
        [
            build_create(item.id, name, description)
            for item, (name, description) in zip(items, names.items(), strict=True)
        ],
    )
    run_tool(database, commit, leased.range)
    return [each.entity for each in decided.decided]


@pytest.mark.parametrize(
    ("entities", "tool", "arguments", "expected"),
    [
        pytest.param(
            [("ledger", "table of postings", ["ledger_tbl"]), ("general ledger", "posting table", ["gl"])],
            "merge_entities",
            {"entities": ["Q2", "Q1"]},
            {
                "id": "Q1",
                "label": "ledger",
                "description": "table of postings",
                "aliases": ["general ledger", "gl", "ledger_tbl"],
            },
            id="merge-keeps-the-lower-id",
        ),
        pytest.param(
            [("account", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q1", "description": "table of customer accounts in billing"},
            {
                "id": "Q1",
                "label": "account",
                "description": "table of customer accounts in billing",
                "aliases": ["acct"],
            },
            id="edit-description",
        ),
        pytest.param(
            [("cust_acct", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q1", "label": "customer account"},
            {
                "id": "Q1",
                "label": "customer account",
                "description": "table of accounts",
                "aliases": ["acct", "cust_acct"],
            },
            id="edit-label-keeps-the-old-one-as-alias",
        ),
        pytest.param(
            [("account", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q1", "aliases": ["ACCT", "account", "acct"]},
            {"id": "Q1", "label": "account", "description": "table of accounts", "aliases": ["ACCT", "acct"]},
            id="edit-aliases-adds",
        ),
        pytest.param(
            [("account", "table of accounts", ["acct"])],
            "edit_entity",
            {"entity": "Q1", "label": "acct"},
            {"id": "Q1", "label": "acct", "description": "table of accounts", "aliases": ["account"]},
            id="edit-label-to-an-alias",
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
    database = find_database(create_store(tmp_path))
    for each in entities:
        create_entity(open_store(database), *each)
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
    database, _ = survey_files(tmp_path, {file: text})
    lowest, middle, highest = create_marked_entities(database, names)
    run_tool(database, merge_entities, [highest, middle])

    result = run_tool(database, merge_entities, [highest, lowest])

    assert (result.id, result.label, result.redirected_from) == (lowest, next(iter(names)), None)
    assert {result.label, *result.aliases} == set(names)
    assert {each.quote for each in run_tool(database, get_mentions, [lowest]).result} == set(names)
    assert [(each.id, each.redirected_from) for each in run_tool(database, get_entities, [middle, highest]).result] == [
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


def create_rewritten_entities(folder: Path, entities: list[tuple[str, str]], rewrite: str) -> tuple[Path, list[int]]:
    database = find_database(create_store(folder))
    ids = [create_entity(open_store(database), *each, []) for each in entities]
    run_tool(database, edit_entity, ids[-1], description=rewrite)
    return database, ids


@parametrize_merges()
def test_merge_keeps_the_descriptions_of_each_entity(
    tmp_path: Path, entities: list[tuple[str, str]], rewrite: str, merges: list[tuple[int, int]], current: str
) -> None:
    """
    Arrange: entities with a description each, and the description of the highest one rewritten.
    Act: merge them in order.
    Assert: the kept entity has its own description, and each entity has every description that it had in its history.
    """
    database, ids = create_rewritten_entities(tmp_path, entities, rewrite)

    for one, other in merges:
        run_tool(database, merge_entities, [ids[one], ids[other]])

    assert run_tool(database, get_entities, [ids[0]]).result[0].description == current
    held = [description for entity in ids for description in list_descriptions(database, entity)]
    assert held == [*(description for _, description in entities), rewrite]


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
    database = find_database(create_store(tmp_path))
    kept, gone = (
        create_entity(open_store(database), *first, []),
        create_entity(open_store(database), *second, []),
    )
    run_tool(database, merge_entities, [kept, gone])

    result = run_tool(database, edit_entity, gone, description=description)

    assert (result.id, result.redirected_from, result.description) == (kept, gone, description)
    assert run_tool(database, get_entities, [kept]).result[0].description == description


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
    database = find_database(create_store(tmp_path))
    entity = create_entity(open_store(database), label, description, [])

    run_tool(database, edit_entity, entity, label=new_label, description=new_description)

    assert [(each.id, each.match) for each in run_tool(database, search_entities, label).result] == [(entity, label)]
    assert list_descriptions(database, entity) == [description, new_description]


@pytest.mark.parametrize(("name", "text", "aliases"), [("orders.sql", "select 1;\n", ["orders script"])])
def test_inventory_file_takes_aliases(tmp_path: Path, name: str, text: str, aliases: list[str]) -> None:
    """
    Arrange: a file in the inventory.
    Act: edit it with new aliases only.
    Assert: it has its name and the new aliases, with its label and description unchanged.
    """
    database, location = survey_files(tmp_path, {name: text})
    file = call_store(open_store(database), find_inventoried, str(location / name))
    assert file is not None
    [before] = run_tool(database, get_entities, [file]).result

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
    database = find_database(create_store(tmp_path))
    entity = create_entity(open_store(database), label, description, [])

    with ThreadPoolExecutor(len(aliases) + 2) as pool:
        for done in [
            pool.submit(partial(run_tool, database, edit_entity), entity, label=new_label),
            pool.submit(partial(run_tool, database, edit_entity), entity, description=new_description),
            *(pool.submit(partial(run_tool, database, edit_entity), entity, aliases=[alias]) for alias in aliases),
        ]:
            done.result()

    [result] = run_tool(database, get_entities, [entity]).result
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
            {"entities": ["Q3", "Q999"]},
            [
                '- entities[1] is "Q999". Q999 is not an entity in the database. Use the id of an entity '
                "such as a result of search_entities.",
            ],
            id="merge-unknown",
        ),
        pytest.param(
            "merge_entities",
            {"entities": ["Q2", "Q3"]},
            [
                '- entities[0] is "Q2". Q2 is a file or directory in the inventory and cannot be merged. A '
                "merge says that entities are the same thing. A link from a thing to the file that defines "
                "it is not supported. Use the id of an entity that is not a file or directory in the "
                "inventory.",
            ],
            id="merge-inventory-file",
        ),
        pytest.param(
            "merge_entities",
            {"entities": ["Q3", "Q3"]},
            ['- entities is ["Q3", "Q3"]. Every id in the list leads to Q3. Use ids of different entities.'],
            id="merge-one-id-twice",
        ),
        pytest.param(
            "merge_entities",
            {"entities": ["Q3"]},
            [
                '- entities is ["Q3"]. List should have at least 2 items after validation, not 1. Use a '
                "list with at least 2 items where each item is a string matching ^Q[1-9][0-9]*$."
            ],
            id="merge-one-id",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q3"},
            [
                '- arguments is {"entity": "Q3"}. An edit needs a label, a description or aliases. Use at '
                "least one of label, description and aliases."
            ],
            id="edit-nothing",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q3", "aliases": []},
            [
                '- arguments is {"entity": "Q3", "aliases": []}. An edit needs a label, a description or '
                "aliases. Use at least one of label, description and aliases."
            ],
            id="edit-with-no-aliases",
        ),
        pytest.param(
            "edit_entity",
            {"entity": "Q4", "description": "Table of  postings"},
            [
                '- description is "Table of  postings". Q3 already has this label and description. Use a '
                "label or description that tells the entity apart from Q3. Or use merge_entities when it "
                "is the same thing as Q3."
            ],
            id="edit-into-a-duplicate",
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
            {"entity": "Q2", "description": "orders", "aliases": ["orders"]},
            [
                '- entity is "Q2". Q2 is a file or directory in the inventory. Its label is its path. Its '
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
    Arrange: a surveyed folder (Q1) with one file (Q2), and two entities (Q3, Q4) that share a label.
    Act: send a merge or an edit that cannot be done.
    Assert: the error has one plain line per problem, and the change log is unchanged.
    """
    database, _ = survey_files(tmp_path, {name: text})
    for each in entities:
        create_entity(open_store(database), *each)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    before = list_changes(database)

    failed, _, message = call_tool(tool, arguments)

    assert failed
    assert message.splitlines()[1:] == lines
    assert list_changes(database) == before


@pytest.mark.parametrize(
    ("first", "second", "said"),
    [(("ledger", "table of postings"), ("journal", "posting table"), "Every id in the list leads to Q1")],
)
def test_merge_of_a_merged_pair_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: tuple[str, str], second: tuple[str, str], said: str
) -> None:
    """
    Arrange: two entities, merged.
    Act: merge the same two ids again.
    Assert: the call is refused because both ids lead to one entity.
    """
    database = find_database(create_store(tmp_path))
    kept, gone = (
        create_entity(open_store(database), *first, []),
        create_entity(open_store(database), *second, []),
    )
    run_tool(database, merge_entities, [kept, gone])
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool(
        "merge_entities", {"entities": [Letter.ENTITY.format_id(each) for each in (gone, kept)]}
    )

    assert failed
    assert said in message


@pytest.mark.parametrize(("name", "text", "description"), [("orders.sql", "select 1;\n", "file in the inventory")])
@pytest.mark.parametrize("rewrite", ["script that reads orders"])
def test_survey_refused_by_a_duplicate_names_the_path_and_the_way_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str, description: str, rewrite: str
) -> None:
    """
    Arrange: a folder with one file, and an entity that has the file's path and the inventory's description.
    Act: call list_inventory on the folder, then edit the entity as the error says and call it again.
    Assert: the first call names the location, the entity and the path, and stores nothing. The second call succeeds.
    """
    database, location = create_location(tmp_path, {name: text})
    label = str(location / name)
    entity = create_entity(create_store(tmp_path), label, description, [])
    holder = Letter.ENTITY.format_id(entity)
    before = list_changes(database)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("list_inventory", {"location": str(location)})
    unchanged = list_changes(database)
    run_tool(database, edit_entity, entity, description=rewrite)
    failed_again, _, _ = call_tool("list_inventory", {"location": str(location)})

    assert failed
    assert message.splitlines()[1:] == [
        f"- location is {format_value(str(location))}. {holder} already has the label {format_value(label)} and the "
        f'description "{description}", which the inventory gives to that path. Use this location again after '
        f"edit_entity gives {holder} another label or description. Or use a location without that path."
    ]
    assert unchanged == before
    assert not failed_again
