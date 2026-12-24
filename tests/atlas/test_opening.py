import asyncio
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from fastmcp import Client
from sqlalchemy import Connection, event

from agent_skills_mcp.atlas.database import opening
from agent_skills_mcp.atlas.database.engine import adapt_uri, build_engine, enable_write_ahead
from agent_skills_mcp.atlas.database.opening import create_database
from agent_skills_mcp.atlas.database.revisions import upgrade_tables
from agent_skills_mcp.atlas.errors.database import DatabaseFailure, ForeignDatabase, NoDatabase, UnknownRevision
from agent_skills_mcp.atlas.settings import DatabaseSettings
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup

from ..replies import join_text
from .tools import open_store


def run_statements(path: Path, *statements: str) -> None:
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        for statement in statements:
            connection.execute(statement)


def make_nothing(_path: Path) -> None:
    pass


def make_empty_file(path: Path) -> None:
    path.touch()


def make_file_without_tables(path: Path) -> None:
    run_statements(path, "PRAGMA journal_mode = WAL", "VACUUM")


def make_foreign_database(path: Path) -> None:
    run_statements(path, "CREATE TABLE zed (body TEXT)")


def make_newer_database(path: Path) -> None:
    open_store(path)
    run_statements(path, "UPDATE alembic_version SET version_num = '9999'")


def make_older_database(path: Path) -> None:
    open_store(path)
    run_statements(path, "UPDATE alembic_version SET version_num = '0002'")


def make_database_without_revision(path: Path) -> None:
    open_store(path)
    run_statements(path, "DROP TABLE alembic_version")


def make_database_without_stamp(path: Path) -> None:
    open_store(path)
    run_statements(path, "PRAGMA application_id = 0")


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    ("make", "refusal"),
    [
        (make_nothing, NoDatabase),
        (make_empty_file, NoDatabase),
        (make_file_without_tables, NoDatabase),
        (make_foreign_database, ForeignDatabase),
        (make_newer_database, UnknownRevision),
        (make_older_database, UnknownRevision),
        (make_database_without_revision, UnknownRevision),
        (make_database_without_stamp, ForeignDatabase),
    ],
)
def test_a_database_that_is_not_ready_gives_no_engine(
    tmp_path: Path, name: str, make: Callable[[Path], None], refusal: type[Exception]
) -> None:
    """
    Arrange: a path with no database, an empty one, one of another program or one of another version.
    Act: get the engine from the settings.
    Assert: it is refused, and the bytes at the path are as before.
    """
    path = tmp_path / name
    make(path)
    before = {each: each.read_bytes() for each in tmp_path.iterdir()}

    with pytest.raises(refusal):
        DatabaseSettings(database=path).get_engine()

    assert {each: each.read_bytes() for each in tmp_path.iterdir()} == before


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_an_engine_does_not_make_a_deleted_database_again(tmp_path: Path, name: str) -> None:
    """
    Arrange: an engine whose database file was deleted.
    Act: connect with the engine.
    Assert: the connection fails, and there is no file.
    """
    engine = open_store(tmp_path / name)
    (tmp_path / name).unlink()

    with pytest.raises(DatabaseFailure):
        engine.connect()

    assert not (tmp_path / name).exists()


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("file:///home/a%20b/x.db", "file:///home/a%20b/x.db"),
        ("file:///C:/data/x.db", "file:///C:/data/x.db"),
        ("file://server/share/x.db", "file:////server/share/x.db"),
    ],
)
def test_a_network_path_has_no_host_in_its_uri(uri: str, expected: str) -> None:
    """
    Arrange: the URI of a local path or of a Windows network path.
    Act: adapt it for SQLite.
    Assert: the host of a network path is part of the path.
    """
    assert adapt_uri(uri) == expected


async def call_atlas(settings: ServerSettings, tool: str, arguments: dict[str, str]) -> tuple[int, bool, str]:
    async with Client(build_server(settings)) as client:
        tools = await client.list_tools()
        result = await client.call_tool(tool, arguments, raise_on_error=False)
        return len(tools), result.is_error, join_text(result.content)


def build_settings(folder: Path, database: Path) -> ServerSettings:
    return ServerSettings(
        data_dir=folder / "data",
        tool_groups=frozenset({ToolGroup.atlas}),
        user_settings=UserSettings(atlas_database=str(database)),
    )


@pytest.mark.parametrize("tool", ["atlas_count_ranges"])
@pytest.mark.parametrize("name", ["absent/atlas.sqlite3"])
def test_a_start_with_a_missing_folder_makes_nothing_and_the_call_names_the_path(
    tmp_path: Path, tool: str, name: str
) -> None:
    """
    Arrange: a database path in a folder that is not there.
    Act: start the server and call a tool.
    Assert: the call is refused with the path, and no file or folder was made.
    """
    _, failed, said = asyncio.run(call_atlas(build_settings(tmp_path, tmp_path / name), tool, {}))

    assert failed
    assert f"There is no database at {tmp_path / name}." in said
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("tool", ["atlas_count_ranges"])
@pytest.mark.parametrize(("blocked", "name"), [("data", "atlas.sqlite3")])
def test_a_data_folder_that_cannot_be_made_does_not_stop_a_database_elsewhere(
    tmp_path: Path, tool: str, blocked: str, name: str
) -> None:
    """
    Arrange: a file at the path of the data folder, and a database path in another folder.
    Act: start the server and call a tool.
    Assert: the database was made and the call succeeds.
    """
    (tmp_path / blocked).touch()

    _, failed, _ = asyncio.run(call_atlas(build_settings(tmp_path, tmp_path / name), tool, {}))

    assert not failed
    assert (tmp_path / name).is_file()


@pytest.mark.parametrize("tool", ["atlas_count_ranges"])
@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    "waits", [{"DATA_ATLAS_START_TIMEOUT_SECONDS": "0.05", "DATA_ATLAS_BUSY_TIMEOUT_SECONDS": "0.05"}]
)
def test_a_locked_empty_file_does_not_stop_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, name: str, waits: dict[str, str]
) -> None:
    """
    Arrange: an empty database file that another program holds, and short waits.
    Act: start the server, list its tools and call one.
    Assert: the tools are listed, and the call fails with the path and the words of SQLite.
    """
    for variable, value in waits.items():
        monkeypatch.setenv(variable, value)

    with closing(sqlite3.connect(tmp_path / name, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        tools, failed, said = asyncio.run(call_atlas(build_settings(tmp_path, tmp_path / name), tool, {}))

    assert tools
    assert failed
    assert f"{tmp_path / name} cannot be used. database is locked" in said


@pytest.mark.parametrize("tool", ["atlas_count_ranges"])
@pytest.mark.parametrize("closed", ["held", "held/atlas.sqlite3"])
@pytest.mark.parametrize("name", ["held/atlas.sqlite3"])
def test_a_closed_path_reaches_the_agent_with_its_reason(
    user_path: Path, close_path: Callable[[Path], Callable[[], None]], tool: str, closed: str, name: str
) -> None:
    """
    Arrange: a database that is closed, or whose folder is closed.
    Act: start the server and call a tool.
    Assert: the call is refused with the path and the reason of the system.
    """
    open_store(user_path / name)
    close_path(user_path / closed)

    _, failed, said = asyncio.run(call_atlas(build_settings(user_path, user_path / name), tool, {}))

    assert failed
    assert str(user_path / name) in said
    assert "Permission denied" in said


@pytest.mark.parametrize("tool", ["atlas_list_inventory"])
@pytest.mark.parametrize(("folder", "name"), [("repo", "atlas.sqlite3")])
@pytest.mark.parametrize("said", ["git is not installed"])
def test_a_server_without_git_says_that_git_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, folder: str, name: str, said: str
) -> None:
    """
    Arrange: a folder, and a PATH without git.
    Act: survey the folder through the server.
    Assert: the refusal says that git is not installed.
    """
    (tmp_path / folder / ".git").mkdir(parents=True)
    monkeypatch.setenv("PATH", str(tmp_path / "absent"))

    _, failed, message = asyncio.run(
        call_atlas(build_settings(tmp_path, tmp_path / name), tool, {"location": str(tmp_path / folder)})
    )

    assert failed
    assert said in message


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("step", ["write_stamp", "create_tables", "get_default_base"])
def test_an_interrupted_creation_can_be_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, step: str
) -> None:
    """
    Arrange: a creation that failed after one of its steps.
    Act: create the database again.
    Assert: it is created, and the settings give its engine.
    """

    def fail(*_args: object) -> None:
        raise OSError

    with monkeypatch.context() as patched, pytest.raises(OSError):
        patched.setattr(opening, step, fail)
        create_database(tmp_path / name, 5, 0.01)

    created = create_database(tmp_path / name, 5, 0.01)

    assert created
    assert DatabaseSettings(database=tmp_path / name).get_engine()


@pytest.mark.parametrize("tools", [("atlas_count_ranges", "get_settings")])
@pytest.mark.parametrize("seconds", [10])
def test_a_waiting_update_does_not_stop_another_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    release_revision: Callable[..., Path],
    tools: tuple[str, str],
    seconds: float,
) -> None:
    """
    Arrange: a server of a later version, and an update of the database that waits.
    Act: call a tool that needs the database, and another tool.
    Assert: the other tool answers while the first one waits.
    """
    database = tmp_path / "atlas.sqlite3"
    open_store(database)
    release_revision()
    waiting, release = threading.Event(), threading.Event()

    def hold(connection: Connection) -> None:
        waiting.set()
        release.wait(seconds)
        upgrade_tables(connection)

    monkeypatch.setattr(opening, "upgrade_tables", hold)

    async def call_both() -> tuple[bool, bool]:
        async with Client(build_server(build_settings(tmp_path, database))) as client:
            first = asyncio.create_task(client.call_tool(tools[0], {}))
            await asyncio.to_thread(waiting.wait, seconds)
            await client.call_tool(tools[1], {})
            answered_first = first.done()
            release.set()
            result = await first
            return answered_first, result.is_error

    assert asyncio.run(call_both()) == (False, False)


@pytest.mark.parametrize(("name", "timeout", "retry"), [("atlas.sqlite3", 0.05, 0.01)])
@pytest.mark.parametrize(
    ("reason", "tried"), [(sqlite3.DatabaseError("damaged"), "once"), (sqlite3.OperationalError("locked"), "again")]
)
def test_only_a_lock_is_tried_again(
    tmp_path: Path, name: str, timeout: float, retry: float, reason: sqlite3.Error, tried: str
) -> None:
    """
    Arrange: an engine on which every statement fails for one reason.
    Act: turn on write-ahead logging.
    Assert: the failure arrives. Only a lock was tried more than once.
    """
    engine = build_engine(tmp_path / name, "rwc", timeout)
    tries: list[object] = []

    def fail(*sent: object) -> None:
        tries.append(sent)
        raise DatabaseFailure(tmp_path / name, reason)

    event.listen(engine, "before_cursor_execute", fail)

    with pytest.raises(DatabaseFailure):
        enable_write_ahead(engine, timeout, retry)

    assert ("once" if len(tries) == 1 else "again") == tried
