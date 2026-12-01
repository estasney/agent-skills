import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastmcp.exceptions import ToolError
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.errors import HandoffNotFoundError, HandoffStorageError
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.models.base import HandoffName, HandoffTitle, ProjectDir

type ToolCaller = Callable[[str, dict[str, Any]], str]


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


@pytest.mark.parametrize("title", ["", "!!!", "  "])
def test_title_without_letters_or_digits_is_rejected(title: str) -> None:
    """
    Arrange: a title with no letter or digit.
    Act: validate it as a HandoffTitle.
    Assert: validation fails, with no fallback name.
    """
    with pytest.raises(ValidationError):
        TypeAdapter(HandoffTitle).validate_python(title)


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

    everything = [summary.name for summary in store.list_handoffs("repo")]
    matched = [summary.name for summary in store.list_handoffs("repo", "VEXICON")]

    assert everything == [newer.name, older.name]
    assert matched == [older.name]


def test_missing_handoff_raises_not_found(store: HandoffStore) -> None:
    """
    Arrange: a project with no handoffs.
    Act: read a handoff that does not exist.
    Assert: the store raises HandoffNotFoundError.
    """
    with pytest.raises(HandoffNotFoundError):
        store.read_handoff("repo", "missing.md")



def test_unreadable_handoff_raises_storage_error(store: HandoffStore) -> None:
    """
    Arrange: a handoff file that is not valid UTF-8.
    Act: read it.
    Assert: the store raises HandoffStorageError, not a raw decode error.
    """
    (store.get_directory("repo") / "broken.md").write_bytes(b"\xff\xfe")

    with pytest.raises(HandoffStorageError, match="Could not read"):
        store.read_handoff("repo", "broken.md")


def test_unwritable_root_raises_storage_error(tmp_path: Path) -> None:
    """
    Arrange: a store whose root is a file, so no project directory can be created.
    Act: save a handoff.
    Assert: the store raises HandoffStorageError, not a raw OSError.
    """
    (tmp_path / "handoffs").write_text("not a directory")
    store = HandoffStore(tmp_path / "handoffs")

    with pytest.raises(HandoffStorageError, match="Could not create"):
        store.save_handoff("repo", "note", "text")


def test_tools_round_trip(call_tool: ToolCaller) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: save a handoff, list it, then read it through the tools.
    Assert: the list is a table with the saved name, and the read returns the saved text.
    """
    saved = call_tool("save_handoff", {"project_dir": "/work/repo", "title": "round trip", "content": "body"})
    name = Path(saved.removeprefix("Saved ")).name

    listing = call_tool("list_handoffs", {"project_dir": "/work/repo"})
    text = call_tool("read_handoff", {"project_dir": "/work/repo", "name": name})

    assert listing.splitlines()[0].split() == ["name", "modified"]
    assert name in listing
    assert text == "body"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"project_dir": "/work/repo", "name": "missing.md"}, "No handoff named 'missing.md'"),
        ({"project_dir": "/work/repo", "name": "../secret.md"}, "no directory part"),
        ({"project_dir": "/", "name": "x.md"}, "directory name"),
        ({"project_dir": "/work/repo", "name": "broken.md"}, "Could not read"),
    ],
)
def test_bad_read_is_a_tool_error(
    data_dir: Path, call_tool: ToolCaller, arguments: dict[str, str], message: str
) -> None:
    """
    Arrange: a missing handoff, a relative path, a project path with no name, or a file that is not UTF-8.
    Act: call read_handoff.
    Assert: the client gets a tool error that names the problem.
    """
    broken = data_dir / "handoffs" / "repo" / "broken.md"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"\xff\xfe")

    with pytest.raises(ToolError, match=message):
        call_tool("read_handoff", arguments)
