import asyncio
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings

type ToolCaller = Callable[[str, dict[str, Any]], str]


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path


def run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine)


@pytest.fixture
def call_tool(data_dir: Path) -> ToolCaller:
    """Call one tool on a fresh in-memory server and return its text content."""

    def call(name: str, arguments: dict[str, Any]) -> str:
        async def once() -> str:
            async with Client(build_server(ServerSettings(data_dir=data_dir))) as client:
                result = await client.call_tool(name, arguments)
                return result.content[0].text

        return run(once())

    return call
