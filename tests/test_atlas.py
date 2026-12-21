import asyncio
import re
import string
import sys
from pathlib import Path

import pytest
from fastmcp import Client

from agent_skills_mcp.atlas.proxy import atlas_command, atlas_database, build_atlas_proxy
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from data_atlas.directives import BadDirective, Directive, directive
from skillbuild.build import bundle_groups
from skillbuild.models import ServerUse


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def test_atlas_group_copies_the_library(repo_root: Path, tmp_path: Path) -> None:
    bundle_groups(repo_root / "catalog", ServerUse(tool_groups=[ToolGroup.atlas]), tmp_path)
    root = tmp_path / "server" / "atlas" / "data-atlas"
    wanted = ["pyproject.toml", "uv.lock", "src/data_atlas/mcp.py", "src/data_atlas/inventory.py"]
    assert [name for name in wanted if not (root / name).exists()] == []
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
        async with Client(build_atlas_proxy([sys.executable, str(script)], tmp_path / "atlas.sqlite3")) as client:
            tool = next(tool.name for tool in await client.list_tools() if tool.name.endswith("probe"))
            return {name: str((await client.call_tool(tool, {"name": name})).data) for name in wanted}

    assert asyncio.run(seen()) == wanted


@pytest.mark.parametrize(
    ("chosen", "variable", "expected"),
    [
        pytest.param(None, "DATA_ATLAS_DATABASE", "{data_dir}/data-atlas.sqlite3", id="default"),
        pytest.param(
            "{tmp_path}/elsewhere/atlas.db", "DATA_ATLAS_DATABASE", "{tmp_path}/elsewhere/atlas.db", id="absolute"
        ),
        pytest.param("atlas.db", "DATA_ATLAS_DATABASE", "{data_dir}/atlas.db", id="relative"),
        pytest.param("sub/atlas.db", "DATA_ATLAS_DATABASE", "{data_dir}/sub/atlas.db", id="relative-folder"),
    ],
)
def test_atlas_proxy_sets_the_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chosen: str | None, variable: str, expected: str
) -> None:
    """
    Arrange: atlas_database unset, absolute or relative in the user settings, DATA_ATLAS_DATABASE set to another file
    in the parent environment, and a working directory other than the data directory.
    Act: start the atlas proxy on a probe server and read DATA_ATLAS_DATABASE inside it.
    Assert: the child sees an absolute path: the chosen file, a relative choice under the data directory, or
    data-atlas.sqlite3 in the data directory when unset.
    """
    data_dir = tmp_path / "data"
    elsewhere = tmp_path / "project"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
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
    monkeypatch.setenv(variable, str(tmp_path / "parent.sqlite3"))
    user_settings = UserSettings(atlas_database=None if chosen is None else chosen.format(tmp_path=tmp_path))
    database = atlas_database(ServerSettings(data_dir=data_dir), user_settings)

    async def seen() -> str:
        async with Client(build_atlas_proxy([sys.executable, str(script)], database)) as client:
            tool = next(tool.name for tool in await client.list_tools() if tool.name.endswith("probe"))
            return str((await client.call_tool(tool, {"name": variable})).data)

    assert asyncio.run(seen()) == expected.format(tmp_path=tmp_path, data_dir=data_dir)


def kept_raw(text: str) -> bool:
    try:
        return directive(f"text={text}") == Directive(prefix=None, start=text, end=None, suffix=None)
    except BadDirective:
        return False


@pytest.mark.parametrize(
    ("instruction", "white_space", "around"),
    [(r"percent-encoded \(encode (.+?); a letter", "white space", "a{}41")],
)
def test_worker_instruction_lists_the_characters_to_percent_encode(
    repo_root: Path, instruction: str, white_space: str, around: str
) -> None:
    """
    Arrange: the worker instruction's list of characters to percent-encode, and each printable ASCII character and
    white space character raw between two hexadecimal digits, so that a raw percent sign changes the text.
    Act: parse a Text Directive that has each text raw as its start term.
    Assert: the characters whose text is refused or read as another text are the ones the instruction lists.
    """
    loop = (repo_root / "catalog" / "partials" / "atlas-loop.md.j2").read_text(encoding="utf-8")
    [listed] = re.findall(instruction, loop)
    named = {one or other for one, other in re.findall(r"`` (`) ``|`([^`])`", listed)}

    refused = {each for each in string.printable if not kept_raw(around.format(each))}

    assert white_space in listed
    assert refused == named | set(string.whitespace)
