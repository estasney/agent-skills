import asyncio
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue

from data_atlas.mcp import build_server
from data_atlas.settings import AtlasSettings


@pytest.fixture
def clear_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    prefix = AtlasSettings.model_config.get("env_prefix", "")
    for name in [each for each in os.environ if each.startswith(prefix)]:
        monkeypatch.delenv(name)


@pytest.mark.usefixtures("clear_variables")
@pytest.mark.parametrize(
    ("tool", "arguments", "missing"),
    [
        pytest.param("get_entities", {"entities": ["Q1"]}, ["DATA_ATLAS_DATABASE"], id="database-only"),
        pytest.param(
            "status",
            {},
            ["DATA_ATLAS_DATABASE", "DATA_ATLAS_LEASE_SECONDS", "DATA_ATLAS_RANGE_MAX"],
            id="ranges",
        ),
        pytest.param(
            "search_entities",
            {"search": "ledger"},
            ["DATA_ATLAS_DATABASE", "DATA_ATLAS_TRIGRAM_THRESHOLD"],
            id="search",
        ),
        pytest.param(
            "lease_range",
            {},
            [
                "DATA_ATLAS_DATABASE",
                "DATA_ATLAS_LEASE_SECONDS",
                "DATA_ATLAS_RANGE_MAX",
                "DATA_ATLAS_TRIGRAM_THRESHOLD",
            ],
            id="ranges-and-search",
        ),
    ],
)
@pytest.mark.parametrize("said", ["- {name} is missing. Use "])
def test_one_error_names_every_missing_variable_that_the_tool_uses(
    tool: str, arguments: dict[str, JsonValue], missing: list[str], said: str
) -> None:
    """
    Arrange: no Data Atlas variable in the environment.
    Act: call a tool.
    Assert: the error has one line for each variable that the tool uses, and no other line.
    """

    async def call() -> tuple[bool, str]:
        async with Client(build_server()) as client:
            result = await client.call_tool(tool, arguments, raise_on_error=False)
            return result.is_error, " ".join(getattr(each, "text", "") for each in result.content)

    failed, text = asyncio.run(call())

    assert failed
    lines = sorted(text.splitlines()[1:])
    assert len(lines) == len(missing)
    assert [name for name, line in zip(missing, lines, strict=True) if said.format(name=name) not in line] == []


@pytest.mark.usefixtures("clear_variables")
@pytest.mark.parametrize(
    ("module", "variable", "name"), [("data_atlas.export_command", "DATA_ATLAS_DATABASE", "atlas.sqlite3")]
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
@pytest.mark.parametrize(("module", "variable"), [("data_atlas.export_command", "DATA_ATLAS_DATABASE")])
def test_the_export_without_a_database_names_the_variable(module: str, variable: str) -> None:
    """
    Arrange: no Data Atlas variable in the environment.
    Act: run the export command.
    Assert: it fails with one line that names the variable.
    """
    done = subprocess.run([sys.executable, "-m", module], capture_output=True, check=False, text=True)

    assert done.returncode
    assert [variable in line for line in done.stderr.splitlines()] == [True]


@pytest.mark.parametrize(("module", "variable", "name"), [("data_atlas.export_command", "DATA_ATLAS_DATABASE", "x.db")])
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
