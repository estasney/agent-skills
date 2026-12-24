import os
import pwd
import shutil
import tempfile
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import time_machine

from agent_skills_mcp.atlas.database import revisions
from agent_skills_mcp.atlas.settings import RangeSettings, SearchSettings, get_variable_name
from agent_skills_mcp.models.settings import UserSettings

from .folding import fold_disk
from .later import read_revisions_in, write_later_revision


@pytest.fixture(scope="package", autouse=True)
def set_default_variables() -> Generator[None]:
    defaults = UserSettings().model_dump()
    with pytest.MonkeyPatch.context() as environment:
        for field in {*RangeSettings.model_fields, *SearchSettings.model_fields}:
            if (name := f"atlas_{field}") in defaults:
                environment.setenv(get_variable_name(field), str(defaults[name]))
        yield


@pytest.fixture(name="clock")
def create_clock() -> Generator[time_machine.Traveller]:
    with time_machine.travel(datetime.now(UTC), tick=False) as traveller:
        yield traveller


@pytest.fixture(name="user_path")
def drop_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path]:
    """Give a folder to a test that closes paths. Root opens every path, so the test runs as another user."""
    if os.geteuid() != 0:
        yield tmp_path
        return
    user = pwd.getpwnam("nobody")
    folder = Path(tempfile.mkdtemp())
    os.chown(folder, user.pw_uid, user.pw_gid)
    monkeypatch.setenv("PATH", os.defpath)
    monkeypatch.setenv("HOME", str(folder))
    os.setresuid(user.pw_uid, user.pw_uid, 0)
    try:
        yield folder
    finally:
        os.setresuid(0, 0, 0)
        shutil.rmtree(folder)


@pytest.fixture(name="close_path")
def build_close_path(user_path: Path) -> Generator[Callable[[Path], Callable[[], None]]]:
    """Close a path. The answer opens it again, and the end of the test opens every path."""
    closed: list[tuple[Path, int]] = []

    def close(path: Path) -> Callable[[], None]:
        mode = path.stat().st_mode
        closed.append((path, mode))
        path.chmod(0)
        return lambda: path.chmod(mode)

    yield close
    for path, mode in closed:
        path.chmod(mode)


@pytest.fixture(name="folded_path")
def build_folded_path(user_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give a folder on a disk that ignores letter case and Unicode forms, as most Macs have."""
    fold_disk(user_path.resolve(), monkeypatch)
    return user_path.resolve()


@pytest.fixture(name="release_revision")
def build_release_revision(tmp_path_factory: pytest.TempPathFactory) -> Generator[Callable[..., Path]]:
    """Give Data Atlas one more revision, as a later version has. It runs the statements after it changes a table."""
    folder = tmp_path_factory.mktemp("later")
    with pytest.MonkeyPatch.context() as patched:

        def release(*statements: str) -> Path:
            write_later_revision(folder, statements)
            read_revisions_in(patched, folder)
            return folder

        yield release
    revisions.read_scripts.cache_clear()
