import asyncio
import os
from datetime import datetime
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.server import HandoffName, HandoffTitle, ProjectDir, build_server
from agent_skills_mcp.settings import ServerSettings


@pytest.fixture
def store(tmp_path: Path) -> HandoffStore:
    return HandoffStore(tmp_path / "handoffs")


@pytest.mark.parametrize(("project_dir", "project"), [("/work/my-repo", "my-repo"), ("/home/a/repo/", "repo")])
def test_project_dir_parses_to_its_directory_name(project_dir: str, project: str) -> None:
    """
    Arrange: a project path, with and without a trailing separator.
    Act: validate it as a ProjectDir.
    Assert: it becomes the directory name, so every checkout of a project shares one store.
    """
    assert TypeAdapter(ProjectDir).validate_python(project_dir) == project


@pytest.mark.parametrize("project_dir", ["/", "", ".."])
def test_project_dir_without_a_name_is_rejected(project_dir: str) -> None:
    """
    Arrange: a path with no directory name.
    Act: validate it as a ProjectDir.
    Assert: validation fails.
    """
    with pytest.raises(ValidationError):
        TypeAdapter(ProjectDir).validate_python(project_dir)


@pytest.mark.parametrize("name", ["../secret.md", "sub/x.md", "notes.txt"])
def test_handoff_name_rejects_paths_and_other_files(name: str) -> None:
    """
    Arrange: a name that holds a path or does not end in .md.
    Act: validate it as a HandoffName.
    Assert: validation fails, so the store never sees it.
    """
    with pytest.raises(ValidationError):
        TypeAdapter(HandoffName).validate_python(name)


def test_title_parses_to_a_slug() -> None:
    """
    Arrange: a title with spaces and punctuation.
    Act: validate it as a HandoffTitle.
    Assert: it becomes a lowercase slug.
    """
    assert TypeAdapter(HandoffTitle).validate_python("Fix the Build!") == "fix-the-build"


def test_save_names_file_by_timestamp_and_slug(store: HandoffStore) -> None:
    """
    Arrange: an empty store.
    Act: save a handoff.
    Assert: the file sits in the project's directory with a timestamp prefix and the slug.
    """
    path = store.save_handoff("my-repo", "fix-the-build", "note", now=datetime(2026, 12, 1, 9, 30))

    assert path == store.root / "my-repo" / "20261201T093000-fix-the-build.md"
    assert path.read_text() == "note"


def test_list_returns_newest_first_and_filters_by_query(store: HandoffStore) -> None:
    """
    Arrange: two handoffs with different modification times and texts.
    Act: list all, then list with a query that matches the text of the older one.
    Assert: the full list is newest first, and the query keeps only the match.
    """
    older = store.save_handoff("repo", "older", "talks about vexicon", now=datetime(2026, 1, 1))
    newer = store.save_handoff("repo", "newer", "talks about hooks", now=datetime(2026, 1, 2))
    os.utime(older, (1, 1))
    os.utime(newer, (2, 2))

    everything = store.list_handoffs("repo")
    matched = store.list_handoffs("repo", "VEXICON")

    assert everything.handoffs == [newer.name, older.name]
    assert matched.handoffs == [older.name]


def call_tools(store: HandoffStore, calls: list[tuple[str, dict[str, str]]]) -> list[str]:
    async def run_calls() -> list[str]:
        async with Client(build_server(store)) as client:
            return [str((await client.call_tool(name, arguments)).data) for name, arguments in calls]

    return asyncio.run(run_calls())


def test_server_round_trip(store: HandoffStore) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: save a handoff, then read it back by the filename in the saved path.
    Assert: the read returns the saved text.
    """
    (saved,) = call_tools(store, [("save_handoff", {"project_dir": "/work/repo", "title": "round trip", "content": "body"})])

    (text,) = call_tools(store, [("read_handoff", {"project_dir": "/work/repo", "name": Path(saved).name})])

    assert text == "body"


def test_invalid_name_is_rejected_at_the_tool(store: HandoffStore) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: read a handoff through a relative path.
    Assert: the call fails before the store runs.
    """
    with pytest.raises(ToolError):
        call_tools(store, [("read_handoff", {"project_dir": "/work/repo", "name": "../secret.md"})])


def test_data_dir_comes_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: AGENT_SKILLS_DATA_DIR set to a temporary directory.
    Act: read the server settings.
    Assert: the data directory follows the variable.
    """
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(tmp_path))

    assert ServerSettings().data_dir == tmp_path
