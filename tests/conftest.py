import asyncio
from collections.abc import Callable, Coroutine, Mapping
from pathlib import Path

import pytest
from fastmcp import Client
from mcp.types import TextContent

from agent_skills_mcp.atlas.sessions import get_engine, get_sessionmaker
from agent_skills_mcp.atlas.settings import get_settings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings

type ToolCaller = Callable[[str, Mapping[str, object]], str]


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """
    A data directory whose settings turn vexicon off, so no test starts a vexicon process.
    The environment names it, so Data Atlas reads its settings from it.
    """
    (tmp_path / "settings.yaml").write_text("vexicon: false\n")
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    return tmp_path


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
