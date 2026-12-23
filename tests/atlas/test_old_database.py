import multiprocessing
import sqlite3
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait
from contextlib import closing
from functools import partial
from pathlib import Path, PurePosixPath

import pytest
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas import log, preparing
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.db import BrokenKey
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.export import build_graph
from agent_skills_mcp.atlas.ids import ensure_reference
from agent_skills_mcp.atlas.lookup import NoLine
from agent_skills_mcp.atlas.mcp import count_ranges, get_entities, get_mentions, lease_range, search_entities
from agent_skills_mcp.atlas.records import Claim, EntityValue, StringValue, build_server_agent
from agent_skills_mcp.atlas.search import find_candidates, search_names
from agent_skills_mcp.atlas.setting_store import require_setting
from agent_skills_mcp.atlas.terms import list_aliases, read_description, read_label
from agent_skills_mcp.atlas.upgrading import get_projection_version
from agent_skills_mcp.atlas.vocabulary import Start

from .reads import apply_edits
from .test_answers import call_tool, resolve_every_range, survey_files
from .test_entities import create_entity, create_store
from .test_unreadable import block_read
from .tools import call_store, find_database, limit_candidates, open_store, run_tool


def restore_old_database(
    folder: Path, contents: dict[str, bytes], script_name: str = "old_database.sql"
) -> tuple[Path, Path]:
    database, location = folder / "atlas.sqlite3", folder / "repo"
    location.mkdir(parents=True)
    for name, data in contents.items():
        (location / name).write_bytes(data)
    script = Path(__file__).with_name(script_name).read_text(encoding="utf-8")
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(script.replace("/old/location", str(location)))
    return database, location


def get_old_contents() -> dict[str, bytes]:
    return {"a.sql": b"a\nsee ledger\n", "b.sql": b"see orders\n", "c.bin": b"\x00\xff"}


def run_statement(database: Path, statement: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection, connection:
        return connection.execute(statement).fetchall()


def run_script(database: Path, statements: list[str]) -> None:
    for statement in statements:
        run_statement(database, statement)


@pytest.mark.parametrize(
    ("entities", "expected"), [(["Q8", "Q7", "Q8"], [("Q8", "M2", 1, "orders"), ("Q7", "M1", 2, "ledger")])]
)
@pytest.mark.parametrize(
    "statements", [pytest.param([], id="decided"), pytest.param(["DELETE FROM listed_text"], id="undecided")]
)
def test_marks_of_an_old_database_gain_their_lines(
    tmp_path: Path, entities: list[str], expected: list[tuple[str, str, int, str]], statements: list[str]
) -> None:
    """
    Arrange: a database that an older version wrote, whose marks have no line, with and without its text decisions.
    Act: get the mentions of two entities, one of them sent twice.
    Assert: each entity is answered once, in the order sent, and each mention has its line.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents())
    for each in statements:
        run_statement(database, each)

    result = run_tool(database, get_mentions, entities)

    assert [(each.entity, each.item, each.line, each.quote) for each in result] == expected


@pytest.mark.parametrize(
    ("changed", "added", "entities", "filled"),
    [("b.sql", b"-- new\n", ["Q8", "Q7"], [("ledger", 2), ("orders", None)])],
)
def test_refused_mentions_keep_the_lines_that_were_filled(
    tmp_path: Path, changed: str, added: bytes, entities: list[str], filled: list[tuple[str, int | None]]
) -> None:
    """
    Arrange: a database that an older version wrote, with one of its two marked files changed.
    Act: get the mentions of the entities of both files.
    Assert: the call is refused, and the line of the unchanged file is stored.
    """
    contents = get_old_contents()
    database, _ = restore_old_database(tmp_path, {**contents, changed: added + contents[changed]})

    with pytest.raises(NoLine) as refused:
        run_tool(database, get_mentions, entities)

    assert [entity for entity, _, _ in refused.value.missing] == [entities[0]]
    assert run_statement(database, "SELECT exact, line FROM annotation ORDER BY id") == filled


@pytest.mark.parametrize(("done", "statement"), [(2, "SELECT line FROM annotation")])
def test_status_reads_an_old_database_without_filling_lines(tmp_path: Path, done: int, statement: str) -> None:
    """
    Arrange: a database that an older version wrote.
    Act: count its ranges.
    Assert: both ranges are done, and no line was filled.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents())

    result = run_tool(database, count_ranges)

    assert (result.done, result.not_leased, result.files_changed, result.files_missing) == (done, 0, 0, 0)
    assert {line for (line,) in run_statement(database, statement)} == {None}


@pytest.mark.parametrize(
    ("deleted", "expected"),
    [
        pytest.param([], 0, id="there"),
        pytest.param(["c.bin"], 1, id="gone"),
        pytest.param(["a.sql"], 1, id="text-gone"),
    ],
)
@pytest.mark.parametrize("forget", ["DELETE FROM listed_text"])
def test_undecided_file_counts_as_missing_only_when_it_is_gone(
    tmp_path: Path, forget: str, deleted: list[str], expected: int
) -> None:
    """
    Arrange: a database that an older version wrote without text decisions, read once, with a file deleted after that.
    Act: count its ranges.
    Assert: the deleted file counts as missing, whether it was text or not.
    """
    database, location = restore_old_database(tmp_path, get_old_contents())
    run_statement(database, forget)
    run_tool(database, count_ranges)
    for name in deleted:
        (location / name).unlink()

    result = run_tool(database, count_ranges)

    assert result.files_missing == expected
    assert run_statement(database, "SELECT count(*) FROM listed_text") == [(0,)]


@pytest.mark.parametrize(("label", "entity"), [("ledger", "Q7")])
def test_old_database_keeps_what_it_recorded(tmp_path: Path, label: str, entity: str) -> None:
    """
    Arrange: a database that an older version wrote, with a copy of its change log.
    Act: search it for an entity.
    Assert: the entity is found, and the change log and the marks are as they were.
    """
    statements = (
        "SELECT * FROM change ORDER BY number",
        "SELECT id, file, version, start, stop, exact FROM annotation",
    )
    database, _ = restore_old_database(tmp_path, get_old_contents())
    before = [run_statement(database, each) for each in statements]

    result = run_tool(database, search_entities, label)

    assert [each.id for each in result] == [entity]
    assert [run_statement(database, each) for each in statements] == before
    assert [each.label for each in run_tool(database, get_entities, [entity])] == [label]


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_database_counts_no_ranges(tmp_path: Path, name: str) -> None:
    """
    Arrange: a database that holds only its start terms.
    Act: count its ranges.
    Assert: every count is zero.
    """
    open_store(tmp_path / name)

    result = run_tool(tmp_path / name, count_ranges)

    assert result == Counts(**dict.fromkeys(Counts.model_fields, 0))


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_database_can_be_exported(tmp_path: Path, name: str) -> None:
    """
    Arrange: a database that holds only its start terms.
    Act: export it.
    Assert: the export has triples.
    """
    store = open_store(tmp_path / name)

    graph = call_store(store, build_graph)

    assert len(graph) > 0


@pytest.mark.parametrize(
    ("blocked", "entities", "filled"), [("b.sql", ["Q8", "Q7"], [("ledger", 2), ("orders", None)])]
)
def test_unreadable_file_keeps_no_other_line_from_being_filled(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    blocked: str,
    entities: list[str],
    filled: list[tuple[str, int | None]],
) -> None:
    """
    Arrange: a database that an older version wrote, with one of its two marked files unreadable.
    Act: get the mentions of the entities of both files.
    Assert: the call is refused for the unreadable file, and the line of the other file is stored.
    """
    database, location = restore_old_database(tmp_path, get_old_contents())
    block_read(location / blocked, monkeypatch)

    with pytest.raises(NoLine) as refused:
        run_tool(database, get_mentions, entities)

    assert [file for _, file, _ in refused.value.missing] == [str(location / blocked)]
    assert run_statement(database, "SELECT exact, line FROM annotation ORDER BY id") == filled


@pytest.mark.parametrize(
    ("label", "description", "dropped"),
    [
        (
            "ledger",
            "table of postings",
            ["term", "term_words", "term_grams", "trigram_name", "trigram", "description", "alias", "redirect"],
        )
    ],
)
@pytest.mark.parametrize("limit", [10])
def test_older_database_gains_terms_on_open(
    tmp_path: Path, label: str, description: str, dropped: list[str], limit: int
) -> None:
    """
    Arrange: a database with an entity, from which the term tables and the projection version are dropped, as in a
    database made before them.
    Act: open it again.
    Assert: the tables are made and filled from the change log, so lookups find the entity.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    run_script(
        find_database(store),
        [
            *(f"DROP TABLE {table}" for table in [*dropped, "alembic_version"]),
            "DELETE FROM setting WHERE name = 'projection'",
        ],
    )
    again = open_store(find_database(store))
    assert [each.id for each in call_store(again, find_candidates, label, limit_candidates(limit))] == [entity]
    assert call_store(again, read_description, entity) == description


@pytest.mark.parametrize(
    ("label", "description", "name", "tokenizer", "version"),
    [("company", "a business", "companies", "unicode61 remove_diacritics 2", "terms-3")],
)
def test_older_full_text_index_rebuilt_on_open(
    tmp_path: Path, label: str, description: str, name: str, tokenizer: str, version: str
) -> None:
    """
    Arrange: a database whose full-text index has the tokenizer and projection version from before stemming.
    Act: open it again.
    Assert: the full-text index stems words, so the plural finds the entity.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    run_script(
        find_database(store),
        [
            "DROP TABLE term_words",
            f"CREATE VIRTUAL TABLE term_words USING fts5 (entity UNINDEXED, key, tokenize = '{tokenizer}')",
            f"UPDATE setting SET value = '{version}' WHERE name = 'projection'",
            "DROP TABLE alembic_version",
        ],
    )

    again = open_store(find_database(store))

    assert run_statement(find_database(again), f"SELECT entity FROM term_words WHERE term_words MATCH '{name}'") == [
        (entity,)
    ]


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        pytest.param(
            ["a.py", "b/c.md"],
            [
                ("a.py", "file in the inventory"),
                ("b", "directory in the inventory"),
                ("b/c.md", "file in the inventory"),
            ],
            id="files-and-folder",
        )
    ],
)
def test_older_inventory_named_on_open(tmp_path: Path, entries: list[str], expected: list[tuple[str, str]]) -> None:
    """
    Arrange: a database with inventory entities written without terms, as before terms existed, and no projection
    version.
    Act: open it again.
    Assert: each file and folder gets its absolute path as label, its name as alias and its fixed description,
    written through the change log.
    """
    root = tmp_path / "repo"
    store = create_store(tmp_path)
    with store.begin() as connection:
        run = ensure_reference(connection, build_server_agent(), root.as_uri())

        def build_claim(prop: Start, value: StringValue | EntityValue) -> Claim:
            return Claim(property=prop, value=value, references=frozenset({run}))

        [source] = apply_edits(
            connection,
            build_server_agent(),
            [
                Create(
                    claims=[
                        build_claim(Start.INSTANCE_OF, EntityValue(id=Start.DIRECTORY)),
                        build_claim(Start.LOCATION, StringValue(value=root.as_uri())),
                    ]
                )
            ],
        )
        made = {".": source}
        for entry in sorted({str(PurePosixPath(each).parent) for each in entries} - {"."}):
            [made[entry]] = apply_edits(
                connection,
                build_server_agent(),
                [
                    Create(
                        claims=[
                            build_claim(Start.INSTANCE_OF, EntityValue(id=Start.DIRECTORY)),
                            build_claim(Start.PATH, StringValue(value=entry)),
                            build_claim(Start.PART_OF, EntityValue(id=source)),
                        ]
                    )
                ],
            )
        for entry in entries:
            [made[entry]] = apply_edits(
                connection,
                build_server_agent(),
                [
                    Create(
                        claims=[
                            build_claim(Start.INSTANCE_OF, EntityValue(id=Start.FILE)),
                            build_claim(Start.PATH, StringValue(value=entry)),
                            build_claim(Start.PART_OF, EntityValue(id=made[str(PurePosixPath(entry).parent)])),
                        ]
                    )
                ],
            )
    run_script(find_database(store), ["DELETE FROM setting WHERE name = 'projection'", "DROP TABLE alembic_version"])
    again = open_store(find_database(store))
    assert [
        (
            call_store(again, read_label, made[entry]),
            call_store(again, read_description, made[entry]),
            call_store(again, list_aliases, made[entry]),
        )
        for entry, _ in expected
    ] == [(str(root / entry), description, [PurePosixPath(entry).name]) for entry, description in expected]
    assert call_store(again, read_label, source) == str(root)
    assert all(change.agent == build_server_agent() for change in call_store(again, log.list_changes)[-len(made) :])


def drop_lines(database: Path) -> None:
    run_script(database, ["ALTER TABLE annotation DROP COLUMN line", "DROP TABLE alembic_version"])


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
    [entity] = [each.id for each in run_tool(database, search_entities, label)]
    drop_lines(database)

    result = run_tool(database, get_mentions, [entity])

    assert [each.line for each in result] == [line]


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
    [entity] = [each.id for each in run_tool(database, search_entities, directive.removeprefix("text="))]
    drop_lines(database)
    (location / name).write_text(added + content, encoding="utf-8")
    with pytest.raises(NoLine):
        run_tool(database, get_mentions, [entity])
    (location / name).write_text(content, encoding="utf-8")

    result = run_tool(database, get_mentions, [entity])

    assert [each.line for each in result] == [line]


@pytest.mark.parametrize(("file", "text", "table"), [("a.txt", "alpha\n", "listed_text")])
def test_a_database_without_the_text_table_still_leases(tmp_path: Path, file: str, text: str, table: str) -> None:
    """
    Arrange: a surveyed file in a database from before the table of text files.
    Act: lease a range.
    Assert: the range holds the text of the file.
    """
    database, _ = survey_files(tmp_path, {file: text})
    run_script(database, [f"DROP TABLE {table}", "DROP TABLE alembic_version"])

    result = run_tool(database, lease_range)

    assert result.text == text


@pytest.mark.parametrize(("label", "sent", "version"), [("status", "statuses", "terms-4")])
@pytest.mark.parametrize("limit", [10])
def test_a_database_from_before_similarity_finds_similar_names_on_open(
    tmp_path: Path, label: str, sent: str, version: str, limit: int
) -> None:
    """
    Arrange: a database with the projection version from before similarity and no table for it.
    Act: open it again.
    Assert: the similar name is found.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, label, [])
    run_script(
        find_database(store),
        [
            "DROP TABLE trigram",
            "DROP TABLE trigram_name",
            f"UPDATE setting SET value = '{version}' WHERE name = 'projection'",
            "DROP TABLE alembic_version",
        ],
    )

    again = open_store(find_database(store))

    assert [each.id for each in call_store(again, search_names, sent, limit_candidates(limit))] == [entity]


def create_database_without_lines(
    folder: Path, kept: tuple[str, str, str], edited: tuple[str, str, str], description: str, added: str
) -> tuple[Path, Path]:
    database, location = survey_files(folder, {kept[0]: kept[1], edited[0]: edited[1]})
    resolve_every_range(database, [kept[2], edited[2]], None, description)
    drop_lines(database)
    (location / edited[0]).write_text(added + edited[1], encoding="utf-8")
    return database, location


def parametrize_edited_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("kept", "edited", "description", "added"),
        [
            (
                ("b.sql", "a\nsee ledger\n", "text=ledger"),
                ("a.sql", "see orders\n", "text=orders"),
                "a database table",
                "-- a new comment line\n",
            )
        ],
    )


@parametrize_edited_files()
def test_status_answers_for_a_database_marked_before_lines_after_a_file_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kept: tuple[str, str, str],
    edited: tuple[str, str, str],
    description: str,
    added: str,
) -> None:
    """
    Arrange: a database whose annotations have no line, with a resolved mention in each of two files. One file has a
    new line added since.
    Act: call status.
    Assert: it answers.
    """
    database, _ = create_database_without_lines(tmp_path, kept, edited, description, added)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, _ = call_tool("status", {})

    assert not failed


@parametrize_edited_files()
@pytest.mark.parametrize(("label", "line"), [("ledger", 2)])
def test_a_mention_in_an_unchanged_file_gets_its_line_after_another_file_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kept: tuple[str, str, str],
    edited: tuple[str, str, str],
    description: str,
    added: str,
    label: str,
    line: int,
) -> None:
    """
    Arrange: a database whose annotations have no line, with a resolved mention in each of two files. One file has a
    new line added since.
    Act: call get_mentions for the entity of the unchanged file.
    Assert: the mention has its line.
    """
    database, _ = create_database_without_lines(tmp_path, kept, edited, description, added)
    entity = run_tool(database, search_entities, label)[0].id
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, result, _ = call_tool("get_mentions", {"entities": [entity]})

    assert not failed
    assert [each["line"] for each in TypeAdapter(list[dict[str, JsonValue]]).validate_python(result)] == [line]


@parametrize_edited_files()
@pytest.mark.parametrize(("label", "said"), [("orders", "- entities is")])
def test_a_mention_without_line_in_a_changed_file_is_refused_with_its_file_and_quote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kept: tuple[str, str, str],
    edited: tuple[str, str, str],
    description: str,
    added: str,
    label: str,
    said: str,
) -> None:
    """
    Arrange: a database whose annotations have no line, with a resolved mention in each of two files. One file has a
    new line added since.
    Act: call get_mentions for the entity of the changed file.
    Assert: the call fails with a plain-language line that names the file and the quote.
    """
    database, location = create_database_without_lines(tmp_path, kept, edited, description, added)
    entity = run_tool(database, search_entities, label)[0].id
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("get_mentions", {"entities": [entity]})

    assert failed
    assert said in message
    assert str(location / edited[0]) in message
    assert edited[2].removeprefix("text=") in message


def dump_database(database: Path) -> list[str]:
    with closing(sqlite3.connect(database)) as connection:
        return list(connection.iterdump())


@pytest.mark.parametrize("script", ["before_alembic.sql"])
@pytest.mark.parametrize(
    "tables",
    [
        (
            "change",
            "reference",
            "entity",
            "counter",
            "chunk",
            "lease",
            "stage_commit",
            "annotation",
            "item",
            "mention",
            "decision",
            "listed_text",
            "latest_listing",
            "unopened",
        )
    ],
)
def test_the_first_open_with_alembic_keeps_every_recorded_row(
    tmp_path: Path, script: str, tables: tuple[str, ...]
) -> None:
    """
    Arrange: a database that the last version without Alembic wrote.
    Act: open it.
    Assert: every table that is not derived from the change log has the same rows.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents(), script)
    before = {table: run_statement(database, f"SELECT * FROM {table}") for table in tables}

    open_store(database)

    assert {table: run_statement(database, f"SELECT * FROM {table}") for table in tables} == before


@pytest.mark.parametrize("script", ["before_alembic.sql"])
@pytest.mark.parametrize(
    "missing",
    [
        pytest.param("DROP INDEX current_value", id="index"),
        pytest.param("DROP TRIGGER change_kept", id="trigger"),
        pytest.param("ALTER TABLE annotation DROP COLUMN line", id="column"),
        pytest.param("DROP TABLE unopened", id="table"),
    ],
)
@pytest.mark.parametrize(
    "names", ["SELECT type, name FROM sqlite_master WHERE name != 'alembic_version' ORDER BY name"]
)
@pytest.mark.parametrize("columns", ["SELECT name FROM pragma_table_info('annotation') ORDER BY name"])
def test_a_missing_part_of_an_old_database_is_made(
    tmp_path: Path, script: str, missing: str, names: str, columns: str
) -> None:
    """
    Arrange: a database from before Alembic, without one index, trigger, column or table.
    Act: open it.
    Assert: it has every index, trigger, column and table again.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents(), script)
    before = [run_statement(database, names), run_statement(database, columns)]
    run_statement(database, missing)

    open_store(database)

    found = [run_statement(database, names), run_statement(database, columns)]
    assert [[row for row in rows if "alembic" not in str(row)] for rows in found] == before


def parametrize_failing_steps() -> pytest.MarkDecorator:
    return pytest.mark.parametrize("step", ["upgrade_tables", "write_contents", "check_foreign_keys"])


def fail_after_step(patched: pytest.MonkeyPatch, step: str) -> None:
    original = getattr(preparing, step)

    def fail_after(*args: object) -> None:
        original(*args)
        raise OSError

    patched.setattr(preparing, step, fail_after)


@pytest.mark.parametrize("script", ["old_database.sql", "before_alembic.sql"])
@parametrize_failing_steps()
def test_a_migration_that_fails_leaves_the_database_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str, step: str
) -> None:
    """
    Arrange: a database from before Alembic, and one step of its migration that fails after its work.
    Act: open the database.
    Assert: the error arrives, and every table and row is as before.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents(), script)
    before = dump_database(database)
    fail_after_step(monkeypatch, step)

    with pytest.raises(OSError):
        open_store(database)

    assert dump_database(database) == before


@pytest.mark.parametrize("script", ["old_database.sql", "before_alembic.sql"])
@parametrize_failing_steps()
def test_a_database_opens_after_a_migration_that_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str, step: str
) -> None:
    """
    Arrange: a database from before Alembic, opened once while one step of its migration failed after its work.
    Act: open the database again.
    Assert: it is migrated.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents(), script)
    with monkeypatch.context() as patched:
        fail_after_step(patched, step)
        with pytest.raises(OSError):
            open_store(database)

    store = open_store(database)

    assert call_store(store, require_setting, "projection") == get_projection_version()


@pytest.mark.parametrize("script", ["before_alembic.sql"])
@pytest.mark.parametrize(("broken", "table"), [("INSERT INTO mention VALUES (1, 99)", "mention")])
def test_a_row_that_breaks_a_key_stops_the_migration_and_stays(
    tmp_path: Path, script: str, broken: str, table: str
) -> None:
    """
    Arrange: a database from before Alembic, with a mention of an annotation that is not there.
    Act: open it.
    Assert: the error names the table, and every row is as before.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents(), script)
    run_statement(database, broken)
    before = dump_database(database)

    with pytest.raises(BrokenKey) as refused:
        open_store(database)

    assert refused.value.table == table
    assert dump_database(database) == before


@pytest.mark.parametrize("script", ["old_database.sql", "before_alembic.sql"])
@pytest.mark.parametrize("processes", [6])
def test_processes_that_migrate_one_database_at_once_all_answer(tmp_path: Path, script: str, processes: int) -> None:
    """
    Arrange: a database from before Alembic.
    Act: count its ranges from several processes at the same time.
    Assert: every process gets the same answer.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents(), script)

    with ProcessPoolExecutor(max_workers=processes, mp_context=multiprocessing.get_context("spawn")) as workers:
        counted = list(workers.map(partial(run_tool, function=count_ranges), [database] * processes))

    assert counted == [run_tool(database, count_ranges)] * processes


@pytest.mark.parametrize("script", ["old_database.sql"])
@pytest.mark.parametrize("databases", [12])
def test_threads_that_migrate_many_databases_at_once_all_succeed(tmp_path: Path, script: str, databases: int) -> None:
    """
    Arrange: several databases from before Alembic.
    Act: open them all from threads of one process at the same time.
    Assert: each one is at the current projection version.
    """
    paths = [restore_old_database(tmp_path / str(index), get_old_contents(), script)[0] for index in range(databases)]

    with ThreadPoolExecutor(databases) as pool:
        stores = list(pool.map(open_store, paths))

    assert {call_store(store, require_setting, "projection") for store in stores} == {get_projection_version()}


@pytest.mark.parametrize("script", ["before_alembic.sql"])
@pytest.mark.parametrize("blocked", [0.3])
def test_a_reading_tool_migrates_after_the_writer_that_it_waited_for(
    tmp_path: Path, script: str, blocked: float
) -> None:
    """
    Arrange: a database from before Alembic, and another program that holds its write lock.
    Act: count the ranges, and let go of the lock while the call waits.
    Assert: the call waited, and then answers.
    """
    database, _ = restore_old_database(tmp_path, get_old_contents(), script)
    other = sqlite3.connect(database, isolation_level=None)
    other.execute("PRAGMA journal_mode=WAL")
    other.execute("BEGIN IMMEDIATE")

    with ThreadPoolExecutor() as pool:
        running = pool.submit(run_tool, database, count_ranges)
        waiting = wait([running], timeout=blocked).not_done
        other.execute("COMMIT")
        result = running.result()
    other.close()

    assert waiting == {running}
    assert result.done == len([name for name in get_old_contents() if name.endswith(".sql")])


@pytest.mark.parametrize("script", ["before_alembic.sql"])
@pytest.mark.parametrize("stored", ["SELECT id, agent FROM reference ORDER BY id"])
@pytest.mark.parametrize(("material", "other"), [("file:///old/location", "file:///elsewhere")])
def test_an_agent_is_stored_and_found_as_the_older_version_stored_it(
    tmp_path: Path, script: str, stored: str, material: str, other: str
) -> None:
    """
    Arrange: a database from before Alembic, with a reference of the server.
    Act: ask for the reference of the same agent and material, and for one of other material.
    Assert: the first is the row that is there. The second is new, and its agent is the same text.
    """
    database, location = restore_old_database(tmp_path, get_old_contents(), script)
    store = open_store(database)

    found = call_store(store, ensure_reference, build_server_agent(), material.replace("/old/location", str(location)))
    made = call_store(store, ensure_reference, build_server_agent(), other)

    agents = {row[0]: row[1] for row in run_statement(database, stored)}
    assert (found, len(agents)) == ("R1", 3)
    assert agents[made] == agents[found]
