import os
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.database.engine import build_engine
from agent_skills_mcp.atlas.export.command import export_atlas
from agent_skills_mcp.atlas.settings import get_variable_prefix

from .ranges import fill_database
from .tools import open_store, run_export
from .writes import create_foreign_table, create_loose_entity


@pytest.fixture
def clear_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [each for each in os.environ if each.startswith(get_variable_prefix())]:
        monkeypatch.delenv(name)


@pytest.mark.usefixtures("clear_variables")
@pytest.mark.parametrize(("variable", "name"), [("DATA_ATLAS_DATABASE", "atlas.sqlite3")])
def test_the_export_needs_only_the_database(tmp_path: Path, variable: str, name: str) -> None:
    """
    Arrange: a database, and DATA_ATLAS_DATABASE as the only Data Atlas variable.
    Act: run the export command.
    Assert: it ends without an error.
    """
    open_store(tmp_path / name)

    done = run_export({variable: str(tmp_path / name)})

    assert (done.returncode, done.stderr) == (0, b"")


@pytest.mark.usefixtures("clear_variables")
@pytest.mark.parametrize("variable", ["DATA_ATLAS_DATABASE"])
def test_the_export_without_a_database_names_the_variable(variable: str) -> None:
    """
    Arrange: no Data Atlas variable in the environment.
    Act: run the export command.
    Assert: it fails with one line that names the variable.
    """
    done = run_export({})

    assert done.returncode
    assert [variable in line for line in done.stderr.decode().splitlines()] == [True]


@pytest.mark.parametrize(("variable", "name", "table"), [("DATA_ATLAS_DATABASE", "x.db", "zed")])
@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        pytest.param([], "Its tables and indexes are zed.", id="database-of-another-program"),
        pytest.param(["extra"], "to the path of the database file.", id="argument"),
    ],
)
def test_the_export_says_what_is_wrong_in_full_sentences(
    tmp_path: Path, variable: str, name: str, table: str, arguments: list[str], said: str
) -> None:
    """
    Arrange: a database that another program made.
    Act: run the export command on it, with and without an argument that it does not take.
    Assert: it fails and its message ends with a full stop.
    """
    create_foreign_table(tmp_path / name, table)

    done = run_export({variable: str(tmp_path / name)}, arguments)

    assert done.returncode
    assert done.stderr.decode().rstrip().endswith(said)


@pytest.mark.parametrize(("variable", "chosen"), [("DATA_ATLAS_DATABASE", "~nobodyhere/x.db")])
def test_the_export_names_the_variable_of_an_unknown_home_folder(variable: str, chosen: str) -> None:
    """
    Arrange: a database path in the home folder of an unknown user.
    Act: run the export command.
    Assert: it fails with one line that names the variable and the path.
    """
    done = run_export({variable: chosen})

    assert done.returncode
    assert [f"- {variable} is " in line and chosen in line for line in done.stderr.decode().splitlines()] == [True]


@pytest.mark.parametrize("variable", ["DATA_ATLAS_DATABASE"])
@pytest.mark.parametrize("name", ["atlas.sqlite3", "absent/atlas.sqlite3"])
def test_the_export_of_a_missing_path_makes_nothing(tmp_path: Path, variable: str, name: str) -> None:
    """
    Arrange: the path of a database that is not there, in a folder that is there or not.
    Act: run the export command.
    Assert: it fails with one line that names the path. It writes no RDF, no file and no folder.
    """
    database = tmp_path / name

    done = run_export({variable: str(database)})

    assert (done.returncode, done.stdout) == (1, b"")
    assert done.stderr.decode().splitlines() == [f"There is no database at {database}."]
    assert list(tmp_path.iterdir()) == []


def fail_export(
    monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes], variables: dict[str, str]
) -> tuple[object, bytes]:
    monkeypatch.setattr(sys, "argv", ["export"])
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit) as ended:
        export_atlas()
    return ended.value.code, capsysbinary.readouterr().out


@pytest.mark.parametrize(("variable", "waits"), [("DATA_ATLAS_DATABASE", {"DATA_ATLAS_BUSY_TIMEOUT_SECONDS": "0.05"})])
@pytest.mark.parametrize("said", ["{database} cannot be used. database is locked."])
def test_the_export_of_a_locked_database_says_so_in_one_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsysbinary: pytest.CaptureFixture[bytes],
    release_revision: Callable[..., Path],
    variable: str,
    waits: dict[str, str],
    said: str,
) -> None:
    """
    Arrange: a database, a later version, another program that holds the write lock, and short waits.
    Act: export with the later version, which has to update the database first.
    Assert: it fails with one line that has the path and the words of SQLite. It writes no RDF.
    """
    database, _ = fill_database(tmp_path)
    release_revision()

    with build_engine(database, "rw", 60).begin():
        ended = fail_export(monkeypatch, capsysbinary, {**waits, variable: str(database)})

    assert ended == (said.format(database=database), b"")


@pytest.mark.parametrize("variable", ["DATA_ATLAS_DATABASE"])
@pytest.mark.parametrize(
    ("name", "closed"), [("held/atlas.sqlite3", "held/atlas.sqlite3"), ("held/atlas.sqlite3", "held")]
)
@pytest.mark.parametrize("said", ["{database} cannot be opened. Permission denied."])
def test_the_export_of_a_closed_path_says_so_in_one_line(
    user_path: Path,
    close_path: Callable[[Path], Callable[[], None]],
    variable: str,
    name: str,
    closed: str,
    said: str,
) -> None:
    """
    Arrange: a database that is closed, or whose folder is closed.
    Act: run the export command.
    Assert: it fails with one line that names the path. It writes no RDF.
    """
    open_store(user_path / name)
    close_path(user_path / closed)

    done = run_export({variable: str(user_path / name)})

    assert (done.returncode, done.stdout) == (1, b"")
    [line] = done.stderr.decode().splitlines()
    assert said.format(database=user_path / name) in line


@pytest.mark.parametrize("variable", ["DATA_ATLAS_DATABASE"])
@pytest.mark.parametrize(
    ("broken", "said"),
    [
        (
            "INSERT INTO mention (item, lease, start, stop, line, quote) VALUES (99, 1, 0, 1, 1, 'a')",
            "{database} cannot be used. Row 3 of the table mention points at a row that is not there.",
        )
    ],
)
def test_the_export_of_a_database_with_a_broken_key_says_so_in_one_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsysbinary: pytest.CaptureFixture[bytes],
    release_revision: Callable[..., Path],
    variable: str,
    broken: str,
    said: str,
) -> None:
    """
    Arrange: a database, and a later version whose revision adds a mention of an item that is not there.
    Act: export with the later version.
    Assert: it fails with one line that has the path, the table and the row. It writes no RDF.
    """
    database, _ = fill_database(tmp_path)
    release_revision(broken)

    ended = fail_export(monkeypatch, capsysbinary, {variable: str(database)})

    assert ended == (said.format(database=database), b"")


@pytest.mark.parametrize("variables", [{"PYTHONIOENCODING": "cp1252"}])
@pytest.mark.parametrize(
    ("variable", "name", "label", "description"),
    [("DATA_ATLAS_DATABASE", "atlas.sqlite3", "\u5143\u5e33", "table of postings")],
)
def test_the_export_is_utf_8_in_every_output_encoding(
    tmp_path: Path, variables: dict[str, str], variable: str, name: str, label: str, description: str
) -> None:
    """
    Arrange: an entity whose label the encoding of the output cannot hold.
    Act: run the export command.
    Assert: it ends without an error, and the label is in the UTF-8 text.
    """
    create_loose_entity(open_store(tmp_path / name), label, description)

    done = run_export({**variables, variable: str(tmp_path / name)})

    assert (done.returncode, done.stderr) == (0, b"")
    assert label in done.stdout.decode("utf-8")
