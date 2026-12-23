import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.lookup import NoLine

from .test_unreadable import block_read
from .tools import build_tools, open_store


def restore_old_database(folder: Path, contents: dict[str, bytes]) -> tuple[Path, Path]:
    database, location = folder / "atlas.sqlite3", folder / "repo"
    location.mkdir()
    for name, data in contents.items():
        (location / name).write_bytes(data)
    script = Path(__file__).with_name("old_database.sql").read_text(encoding="utf-8")
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(script.replace("/old/location", str(location)))
    return database, location


def get_old_contents() -> dict[str, bytes]:
    return {"a.sql": b"a\nsee ledger\n", "b.sql": b"see orders\n", "c.bin": b"\x00\xff"}


def run_statement(database: Path, statement: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection, connection:
        return connection.execute(statement).fetchall()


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

    result = build_tools(database).get_mentions(entities)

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
        build_tools(database).get_mentions(entities)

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

    result = build_tools(database).count_ranges()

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
    build_tools(database).count_ranges()
    for name in deleted:
        (location / name).unlink()

    result = build_tools(database).count_ranges()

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

    result = build_tools(database).search_entities(label)

    assert [each.id for each in result] == [entity]
    assert [run_statement(database, each) for each in statements] == before
    assert [each.label for each in build_tools(database).get_entities([entity])] == [label]


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_database_counts_no_ranges(tmp_path: Path, name: str) -> None:
    """
    Arrange: a database that holds only its start terms.
    Act: count its ranges.
    Assert: every count is zero.
    """
    open_store(tmp_path / name).database.close()

    result = build_tools(tmp_path / name).count_ranges()

    assert result == Counts(**dict.fromkeys(Counts.model_fields, 0))


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_database_can_be_exported(tmp_path: Path, name: str) -> None:
    """
    Arrange: a database that holds only its start terms.
    Act: export it.
    Assert: the export has triples.
    """
    store = open_store(tmp_path / name)

    graph = store.exporter.build_graph()

    store.database.close()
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
        build_tools(database).get_mentions(entities)

    assert [file for _, file, _ in refused.value.missing] == [str(location / blocked)]
    assert run_statement(database, "SELECT exact, line FROM annotation ORDER BY id") == filled
