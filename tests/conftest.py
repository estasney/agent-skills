import asyncio
from collections.abc import Callable, Coroutine, Iterator, Mapping
from pathlib import Path

import pytest
from fastmcp import Client
from mcp.types import TextContent

from agent_skills_mcp.atlas import index
from agent_skills_mcp.atlas.claims import Found, UnrecognizedClaim, stored_claim
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings
from tests.atlas_db import Atlases

type ToolCaller = Callable[[str, Mapping[str, object]], str]


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """A data directory whose settings turn vexicon off, so no test starts a vexicon process."""
    (tmp_path / "settings.yaml").write_text("vexicon: false\n")
    return tmp_path


@pytest.fixture
def atlas_databases() -> Iterator[Atlases]:
    """The registry of atlas databases, as the server's lifespan owns it, disposed at the end of the test."""
    with Atlases() as databases:
        yield databases


def run[T](coroutine: Coroutine[object, object, T]) -> T:
    return asyncio.run(coroutine)


def tool_caller(data_dir: Path) -> ToolCaller:
    """Call one tool on a fresh in-memory server of the data directory and return its text content."""

    def call(name: str, arguments: Mapping[str, object]) -> str:
        async def once() -> str:
            async with Client(
                build_server(ServerSettings(data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0"))
            ) as client:
                result = await client.call_tool(name, dict(arguments))
                match result.content[0]:
                    case TextContent(text=text):
                        return text
                    case other:
                        raise TypeError(f"expected text content, got {type(other).__name__}")

        return run(once())

    return call


@pytest.fixture
def call_tool(data_dir: Path) -> ToolCaller:
    """Call one tool on a fresh in-memory server and return its text content."""
    return tool_caller(data_dir)


@pytest.fixture
def parsed_records(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The id of each claim record that the index parses while the test runs."""
    ids: list[str] = []

    def counting(claim_id: str, kind: str, record: str, state: str | None) -> Found | UnrecognizedClaim:
        ids.append(claim_id)
        return stored_claim(claim_id, kind, record, state)

    monkeypatch.setattr(index, "stored_claim", counting)
    yield ids
