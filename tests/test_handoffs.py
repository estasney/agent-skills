import asyncio
import os
from datetime import datetime
from pathlib import Path

import pytest
from fastmcp import Client

from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.server import build_server


@pytest.fixture
def store(tmp_path: Path) -> HandoffStore:
    return HandoffStore(tmp_path / "handoffs")


def test_save_names_file_by_timestamp_and_slug(store: HandoffStore) -> None:
    """
    Arrange: an empty store.
    Act: save a handoff with a title that holds spaces and punctuation.
    Assert: the file sits in the project's directory with a timestamp prefix and a slug.
    """
    path = store.save("/work/my-repo", "Fix the Build!", "note", now=datetime(2026, 12, 1, 9, 30))

    assert path == store.root / "my-repo" / "20261201T093000-fix-the-build.md"
    assert path.read_text() == "note"


def test_list_returns_newest_first_and_filters_by_query(store: HandoffStore) -> None:
    """
    Arrange: two handoffs with different modification times and texts.
    Act: list all, then list with a query that matches the text of the older one.
    Assert: the full list is newest first, and the query keeps only the match.
    """
    older = store.save("/work/repo", "older", "talks about vexicon", now=datetime(2026, 1, 1))
    newer = store.save("/work/repo", "newer", "talks about hooks", now=datetime(2026, 1, 2))
    os.utime(older, (1, 1))
    os.utime(newer, (2, 2))

    everything = store.list("/work/repo")
    matched = store.list("/work/repo", "VEXICON")

    assert everything.handoffs == [newer.name, older.name]
    assert matched.handoffs == [older.name]


def test_read_rejects_paths_outside_the_project(store: HandoffStore) -> None:
    """
    Arrange: a handoff in one project and a file outside every project directory.
    Act: read the other file through a relative path.
    Assert: the read raises FileNotFoundError.
    """
    store.save("/work/repo", "inside", "ok")
    (store.root / "secret.md").write_text("no")

    with pytest.raises(FileNotFoundError):
        store.read("/work/repo", "../secret.md")


def test_projects_share_storage_across_paths_with_the_same_name(store: HandoffStore) -> None:
    """
    Arrange: a handoff saved from one checkout of a project.
    Act: list from another checkout with the same directory name.
    Assert: the handoff is listed, as it is for Claude Code and Copilot on the same project.
    """
    saved = store.save("/home/a/repo", "shared", "text")

    listing = store.list("/tmp/other/repo")

    assert listing.handoffs == [saved.name]


def test_server_round_trip(store: HandoffStore) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: save a handoff, list it, then read it through the tools.
    Assert: the read returns the saved text.
    """

    (store.root.parent / "settings.yaml").write_text("vexicon: false\n")

    async def round_trip() -> str:
        async with Client(build_server(store.root.parent)) as client:
            saved = await client.call_tool(
                "save_handoff", {"project_dir": "/work/repo", "title": "round trip", "content": "body"}
            )
            listing = await client.call_tool("list_handoffs", {"project_dir": "/work/repo"})
            name = listing.structured_content["handoffs"][0]
            assert saved.data.endswith(name)
            result = await client.call_tool("read_handoff", {"project_dir": "/work/repo", "name": name})
            return result.data

    assert asyncio.run(round_trip()) == "body"
