import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastmcp.exceptions import ToolError
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.models.base import HandoffNameParam, HandoffSlug, ProjectDir
from agent_skills_mcp.models.names import HandoffName, ProjectName, Slug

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


@pytest.mark.parametrize(
    "name", ["../20261201T093000-x", "20261201T093000-x.md", "notes", "20261201T093000-Fix", "sub/20261201T093000-x"]
)
def test_handoff_name_must_match_the_saved_form(name: str) -> None:
    """
    Arrange: a value that is a path, a file name, or not in the `<timestamp>-<slug>` form.
    Act: validate it as a HandoffNameParam.
    Assert: validation fails, so the store never sees it.
    """
    with pytest.raises(ValidationError):
        TypeAdapter(HandoffNameParam).validate_python(name)


def test_title_parses_to_a_slug() -> None:
    """
    Arrange: a title with spaces and punctuation.
    Act: validate it as a HandoffSlug.
    Assert: it becomes a lowercase slug.
    """
    assert TypeAdapter(HandoffSlug).validate_python("Fix the Build!") == "fix-the-build"


@pytest.mark.parametrize("title", ["", "!!!", "  "])
def test_title_without_letters_or_digits_is_rejected(title: str) -> None:
    """
    Arrange: a title with no letter or digit.
    Act: validate it as a HandoffSlug.
    Assert: validation fails, with no fallback name.
    """
    with pytest.raises(ValidationError):
        TypeAdapter(HandoffSlug).validate_python(title)


def test_save_names_the_handoff_by_timestamp_and_slug(store: HandoffStore) -> None:
    """
    Arrange: an empty store.
    Act: save a handoff.
    Assert: it is stored as `<timestamp>-<slug>.md` in the project's directory.
    """
    path = store.save_handoff(ProjectName("my-repo"), Slug("fix-the-build"), "note", now=datetime(2026, 12, 1, 9, 30))

    assert path == store.root / "my-repo" / "20261201T093000-fix-the-build.md"
    assert path.read_text() == "note"


def test_list_returns_names_newest_first_and_filters_by_query(store: HandoffStore) -> None:
    """
    Arrange: two handoffs with different modification times and texts.
    Act: list all, then list with a query that matches the text of the older one.
    Assert: names come without the file extension, newest first, and the query keeps only the match.
    """
    older = store.save_handoff(ProjectName("repo"), Slug("older"), "talks about vexicon", now=datetime(2026, 1, 1))
    newer = store.save_handoff(ProjectName("repo"), Slug("newer"), "talks about hooks", now=datetime(2026, 1, 2))
    os.utime(older, (1, 1))
    os.utime(newer, (2, 2))

    everything = store.list_handoffs(ProjectName("repo"))
    matched = [summary.name for summary in store.list_handoffs(ProjectName("repo"), "VEXICON")]

    assert [summary.name for summary in everything] == [newer.stem, older.stem]
    assert all(summary.modified.tzinfo is not None for summary in everything)
    assert matched == [older.stem]


def test_list_skips_files_that_are_not_handoffs(store: HandoffStore) -> None:
    """
    Arrange: a project directory with one handoff and one other Markdown file.
    Act: list the handoffs.
    Assert: only the handoff is listed.
    """
    saved = store.save_handoff(ProjectName("repo"), Slug("note"), "text")
    (saved.parent / "README.md").write_text("not a handoff", encoding="utf-8")

    names = [summary.name for summary in store.list_handoffs(ProjectName("repo"))]

    assert names == [saved.stem]


@pytest.mark.parametrize(
    ("name_type", "value"),
    [(ProjectName, ".."), (ProjectName, "a/b"), (Slug, "Fix"), (Slug, "a--b"), (HandoffName, "../20261201T093000-x")],
)
def test_name_types_reject_invalid_values(name_type: type[str], value: str) -> None:
    """
    Arrange: a value that breaks the type's rule.
    Act: create the type directly, as any caller of the store must.
    Assert: creation fails, so the store cannot receive the value.
    """
    with pytest.raises(ValueError, match="must be"):
        name_type(value)


def test_tools_round_trip(call_tool: ToolCaller) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: save a handoff, list it, then read it by the listed name.
    Assert: the list is a table, and the read returns the saved text.
    """
    call_tool("save_handoff", {"project_dir": "/work/repo", "slug": "round trip", "content": "body"})

    listing = call_tool("list_handoffs", {"project_dir": "/work/repo"})
    name = listing.splitlines()[1].split()[0]
    text = call_tool("read_handoff", {"project_dir": "/work/repo", "name": name})

    assert listing.splitlines()[0].split() == ["name", "modified"]
    assert name.endswith("-round-trip")
    assert text == "body"


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"project_dir": "/work/repo", "name": "20261201T093000-missing"}, "No handoff named '20261201T093000-missing'"),
        ({"project_dir": "/work/repo", "name": "20261201T093000-broken"}, "Could not read handoff"),
        ({"project_dir": "/work/repo", "name": "../20261201T093000-x"}, "must be a handoff name"),
        ({"project_dir": "/", "name": "20261201T093000-x"}, "directory name"),
    ],
)
def test_bad_read_is_a_tool_error(
    data_dir: Path, call_tool: ToolCaller, arguments: dict[str, str], message: str
) -> None:
    """
    Arrange: a missing handoff, a file that is not UTF-8, a name in the wrong form, or a project path with no name.
    Act: call read_handoff.
    Assert: the client gets an error result that names the problem.
    """
    broken = data_dir / "handoffs" / "repo" / "20261201T093000-broken.md"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"\xff\xfe")

    with pytest.raises(ToolError, match=message):
        call_tool("read_handoff", arguments)
