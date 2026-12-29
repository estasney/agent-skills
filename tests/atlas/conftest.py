import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Protocol

import pytest
from fastmcp import Client
from mcp.types import TextContent

from agent_skills_mcp.atlas.sessions import get_engine, get_sessionmaker
from agent_skills_mcp.atlas.settings import get_settings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from tests.conftest import run


class Reply(Protocol):
    """A JSON reply of a tool. A test reads into it with keys and indexes."""

    def __getitem__(self, key: str | int, /) -> "Reply": ...

    def __iter__(self) -> Iterator["Reply"]: ...

    def __len__(self) -> int: ...


type Atlas = Callable[..., Reply]

TEXT = "# Orders\nThe customer_account table joins SalesOrderHeader.\nEach customer account has orders.\n"


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A data directory that the environment names. The settings of the test are read from it."""
    path = tmp_path / "data"
    path.mkdir()
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(path))
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    return path


@pytest.fixture
def atlas(data_dir: Path) -> Atlas:
    """Call one Data Atlas tool on a server that starts for the call, and return its reply."""

    def call(name: str, **arguments: object) -> Reply:
        async def once() -> Reply:
            settings = ServerSettings(data_dir=data_dir, tool_groups=frozenset({ToolGroup.atlas}))
            async with Client(build_server(settings)) as client:
                result = await client.call_tool(f"atlas_{name}", arguments)
                match result.content[0]:
                    case TextContent(text=text):
                        return json.loads(text)
                    case other:
                        raise TypeError(f"expected text content, got {type(other).__name__}")

        return run(once())

    return call


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A folder outside a repository with one text file."""
    path = tmp_path / "folder"
    (path / "docs").mkdir(parents=True)
    (path / "docs" / "orders.md").write_text(TEXT)
    return path


@pytest.fixture
def range_id(atlas: Atlas, folder: Path) -> str:
    """The R id of the one range of the folder, at the mark stage."""
    atlas("ingest_location", root_folder=str(folder))
    (only,) = atlas("list_pending_ranges", root_folder=str(folder))["unmarked"]
    return str(only)


@pytest.fixture
def finished(atlas: Atlas, range_id: str) -> dict[str, str]:
    """The Q id of each name of the one range, which is done. Every name is an entity of its own."""
    names = ["customer_account", "SalesOrderHeader", "customer%20account", "has%20-,orders"]
    atlas("mark_range", marks={"range": range_id, "directives": [f"text={name}" for name in names], "complete": True})
    mentions = atlas("list_unresolved_mentions", range=range_id)["result"]
    labels = [str(mention["quotes"][0]) for mention in mentions]
    created = atlas(
        "create_entities",
        entities=[{"label": label, "description": f"the {label} of the shop"} for label in labels],
    )["entities_created"]
    atlas(
        "resolve_mentions",
        range=range_id,
        resolutions=[
            {"mention": mention["id"], "entity": entity["id"]}
            for mention, entity in zip(mentions, created, strict=True)
        ],
    )
    return {str(entity["label"]): str(entity["id"]) for entity in created}
