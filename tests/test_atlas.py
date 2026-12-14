import asyncio
import sys
from pathlib import Path

import pytest
from fastmcp import Client

from agent_skills_mcp.atlas.proxy import atlas_command, build_atlas_proxy
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from skillbuild.build import bundle_groups
from skillbuild.models import ServerUse


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def test_atlas_group_copies_the_library(repo_root: Path, tmp_path: Path) -> None:
    bundle_groups(repo_root / "catalog", ServerUse(tool_groups=[ToolGroup.atlas]), tmp_path)
    root = tmp_path / "server" / "atlas" / "data-atlas"
    wanted = ["pyproject.toml", "uv.lock", "src/data_atlas/mcp.py", "src/data_atlas/views", "vocab/source-kind.jsonld"]
    assert [name for name in wanted if not (root / name).exists()] == []
    assert not (root / "corpus").exists()
    assert not list(root.rglob("__pycache__"))


def test_other_groups_copy_no_library(repo_root: Path, tmp_path: Path) -> None:
    bundle_groups(repo_root / "catalog", ServerUse(tool_groups=[ToolGroup.handoffs]), tmp_path)
    assert not (tmp_path / "server" / "atlas").exists()


def test_atlas_command_needs_a_project(repo_root: Path, tmp_path: Path) -> None:
    assert atlas_command(ServerSettings(data_dir=tmp_path, atlas_dir=tmp_path)) is None
    command = atlas_command(ServerSettings(data_dir=tmp_path, atlas_dir=repo_root / "data-atlas"))
    assert command is not None
    assert command[0] == "uv"
    assert "--frozen" in command
    assert command[-1] == "data-atlas-mcp"


def test_atlas_group_without_library_mounts_nothing(tmp_path: Path) -> None:
    settings = ServerSettings(data_dir=tmp_path, atlas_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))

    async def listed() -> list[str]:
        async with Client(build_server(settings)) as client:
            return [tool.name for tool in await client.list_tools()]

    assert [name for name in asyncio.run(listed()) if name.startswith("atlas")] == []


def test_atlas_proxy_passes_the_parent_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "probe.py"
    script.write_text(
        "import os\n"
        "from fastmcp import FastMCP\n"
        "mcp = FastMCP('probe')\n"
        "@mcp.tool\n"
        "def probe(name: str) -> str:\n"
        "    return os.environ.get(name, '')\n"
        "mcp.run(show_banner=False)\n"
    )
    wanted = {
        "HTTPS_PROXY": "http://proxy.invalid:3128",
        "SSL_CERT_FILE": str(tmp_path / "ca.pem"),
        "UV_SYSTEM_CERTS": "1",
    }
    for name, value in wanted.items():
        monkeypatch.setenv(name, value)

    async def seen() -> dict[str, str]:
        async with Client(build_atlas_proxy([sys.executable, str(script)])) as client:
            tool = next(tool.name for tool in await client.list_tools() if tool.name.endswith("probe"))
            return {name: str((await client.call_tool(tool, {"name": name})).data) for name in wanted}

    assert asyncio.run(seen()) == wanted
