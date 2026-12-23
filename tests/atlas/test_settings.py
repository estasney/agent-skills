import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.settings import get_variable_prefix


@pytest.fixture
def clear_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [each for each in os.environ if each.startswith(get_variable_prefix())]:
        monkeypatch.delenv(name)


@pytest.mark.usefixtures("clear_variables")
@pytest.mark.parametrize(
    ("module", "variable", "name"), [("agent_skills_mcp.atlas.export_command", "DATA_ATLAS_DATABASE", "atlas.sqlite3")]
)
def test_the_export_needs_only_the_database(tmp_path: Path, module: str, variable: str, name: str) -> None:
    """
    Arrange: DATA_ATLAS_DATABASE as the only Data Atlas variable.
    Act: run the export command.
    Assert: it ends without an error.
    """
    done = subprocess.run(
        [sys.executable, "-m", module],
        capture_output=True,
        check=False,
        env={**os.environ, variable: str(tmp_path / name)},
    )

    assert (done.returncode, done.stderr) == (0, b"")


@pytest.mark.usefixtures("clear_variables")
@pytest.mark.parametrize(("module", "variable"), [("agent_skills_mcp.atlas.export_command", "DATA_ATLAS_DATABASE")])
def test_the_export_without_a_database_names_the_variable(module: str, variable: str) -> None:
    """
    Arrange: no Data Atlas variable in the environment.
    Act: run the export command.
    Assert: it fails with one line that names the variable.
    """
    done = subprocess.run([sys.executable, "-m", module], capture_output=True, check=False, text=True)

    assert done.returncode
    assert [variable in line for line in done.stderr.splitlines()] == [True]


@pytest.mark.parametrize(
    ("module", "variable", "name"), [("agent_skills_mcp.atlas.export_command", "DATA_ATLAS_DATABASE", "x.db")]
)
@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        pytest.param([], "Its tables and indexes are zed.", id="database-of-another-program"),
        pytest.param(["extra"], "to the path of the database file.", id="argument"),
    ],
)
def test_the_export_says_what_is_wrong_in_full_sentences(
    tmp_path: Path, module: str, variable: str, name: str, arguments: list[str], said: str
) -> None:
    """
    Arrange: a database that another program made.
    Act: run the export command on it, with and without an argument that it does not take.
    Assert: it fails and its message ends with a full stop.
    """
    with sqlite3.connect(tmp_path / name) as connection:
        connection.execute("CREATE TABLE zed (body TEXT)")
    connection.close()

    done = subprocess.run(
        [sys.executable, "-m", module, *arguments],
        capture_output=True,
        check=False,
        env={**os.environ, variable: str(tmp_path / name)},
        text=True,
    )

    assert done.returncode
    assert done.stderr.rstrip().endswith(said)


@pytest.mark.parametrize(
    ("module", "variable", "chosen"),
    [("agent_skills_mcp.atlas.export_command", "DATA_ATLAS_DATABASE", "~nobodyhere/x.db")],
)
def test_the_export_names_the_variable_of_an_unknown_home_folder(module: str, variable: str, chosen: str) -> None:
    """
    Arrange: a database path in the home folder of an unknown user.
    Act: run the export command.
    Assert: it fails with one line that names the variable and the path.
    """
    done = subprocess.run(
        [sys.executable, "-m", module],
        capture_output=True,
        check=False,
        env={**os.environ, variable: chosen},
        text=True,
    )

    assert done.returncode
    assert [f"- {variable} is " in line and chosen in line for line in done.stderr.splitlines()] == [True]
