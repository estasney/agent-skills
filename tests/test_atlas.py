import asyncio
import re
import shlex
import string
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.extraction.directives import Directive, parse_directive
from agent_skills_mcp.atlas.settings import read_settings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.user_settings.errors import BadSettings
from agent_skills_mcp.user_settings.find import find_settings_file, find_user_settings
from agent_skills_mcp.uv_commands import build_sync_command
from skillbuild.build import build_catalog
from skillbuild.catalog import load_harnesses
from skillbuild.render import create_environment, render_hooks
from tests.atlas.tools import read_parameter_text
from tests.replies import join_text


async def call_tool(settings: ServerSettings, tool: str) -> tuple[bool, list[str]]:
    async with Client(build_server(settings)) as client:
        result = await client.call_tool(tool, {}, raise_on_error=False)
        return result.is_error, join_text(result.content).splitlines()


@pytest.fixture(name="built", scope="module")
def build_plugins(pytestconfig: pytest.Config, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("built")
    build_catalog(pytestconfig.rootpath, out)
    return out


@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
@pytest.mark.parametrize(("folder", "expected"), [("server/src/agent_skills_mcp/atlas", ["data-atlas"])])
def test_only_a_plugin_with_the_atlas_group_gets_the_atlas_folder(
    built: Path, harness: str, folder: str, expected: list[str]
) -> None:
    """
    Arrange: a fresh build.
    Act: list the plugins that have the Data Atlas folder in their server.
    Assert: the plugin that turns on the atlas group is the only one.
    """
    plugins = [each.name for each in (built / "plugins" / harness).iterdir() if (each / folder).exists()]

    assert plugins == expected


@pytest.mark.parametrize(
    ("plugin", "group"),
    [
        pytest.param("data-atlas", "atlas", id="atlas"),
        pytest.param("handoff", "handoffs", id="handoffs"),
        pytest.param("lessons", "vexicon", id="vexicon"),
    ],
)
@pytest.mark.parametrize(
    "code",
    [
        "import sys\n"
        "from pathlib import Path\n"
        "from agent_skills_mcp import server\n"
        "from agent_skills_mcp.settings import ServerSettings, ToolGroup\n"
        "server.build_server(ServerSettings(data_dir=Path(sys.argv[1]), tool_groups=frozenset({ToolGroup(sys.argv[2])})))\n"
        "print(server.__file__)\n"
    ],
)
def test_the_server_of_each_plugin_can_be_built(
    built: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plugin: str, group: str, code: str
) -> None:
    """
    Arrange: the server files of a built plugin, first on the import path.
    Act: build the server with the tool group of that plugin in a new process.
    Assert: it uses the files of the plugin and ends without an error.
    """
    source = built / "plugins/claude-code" / plugin / "server/src"
    monkeypatch.setenv("PYTHONPATH", str(source))

    done = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path), group], cwd=tmp_path, capture_output=True, check=False, text=True
    )

    assert (done.returncode, done.stderr) == (0, "")
    assert Path(done.stdout.strip()).is_relative_to(source)


@pytest.mark.parametrize(
    ("chosen", "expected"),
    [
        pytest.param("{{}}", "{data_dir}/data-atlas.sqlite3", id="default"),
        pytest.param("atlas_database: {tmp_path}/elsewhere/atlas.db", "{tmp_path}/elsewhere/atlas.db", id="absolute"),
        pytest.param("atlas_database: atlas.db", "{data_dir}/atlas.db", id="relative"),
        pytest.param("atlas_database: sub/atlas.db", "{data_dir}/sub/atlas.db", id="relative-folder"),
    ],
)
def test_the_atlas_database_comes_from_the_settings_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chosen: str, expected: str
) -> None:
    """
    Arrange: atlas_database unset, absolute or relative in the settings file, and a working directory other than
    the data directory.
    Act: read the Data Atlas settings.
    Assert: the database is an absolute path. It is the chosen file, or a relative choice under the data directory. It
    is data-atlas.sqlite3 in the data directory when the setting is unset.
    """
    data_dir = tmp_path / "data"
    elsewhere = tmp_path / "project"
    data_dir.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    settings = ServerSettings(data_dir=data_dir)
    find_settings_file(settings).write_text(chosen.format(tmp_path=tmp_path))

    found = read_settings(settings, find_user_settings(settings))

    assert found.database == Path(expected.format(tmp_path=tmp_path, data_dir=data_dir))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "atlas_range_max: 250\natlas_lease_seconds: 90\natlas_trigram_threshold: 0.5\n",
            {"range_max": 250, "lease_seconds": 90, "trigram_threshold": 0.5},
            id="chosen",
        ),
        pytest.param("", {"range_max": 20000, "lease_seconds": 600, "trigram_threshold": 0.3}, id="default"),
    ],
)
def test_the_atlas_limits_come_from_the_settings_file(tmp_path: Path, text: str, expected: dict[str, float]) -> None:
    """
    Arrange: a settings file with a range size, a lease time and a trigram threshold, or with none of them.
    Act: read the Data Atlas settings.
    Assert: they hold the values of the file, or the defaults.
    """
    settings = ServerSettings(data_dir=tmp_path)
    find_settings_file(settings).write_text(text)

    found = read_settings(settings, find_user_settings(settings))

    assert {name: getattr(found, name) for name in expected} == expected


@pytest.mark.parametrize(
    ("script", "code", "sent"),
    [
        (
            "#!/bin/sh\n/bin/cat\n",
            "from pathlib import Path\n"
            "from agent_skills_mcp.atlas.inventory.git import run_git\n"
            "print(run_git(Path.cwd()).stdout)\n",
            "message for the server",
        )
    ],
)
def test_git_cannot_read_the_input_of_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str, code: str, sent: str
) -> None:
    """
    Arrange: a git that copies its input to its output, and a process that has text on its own input.
    Act: run git in that process.
    Assert: git reads nothing.
    """
    program = tmp_path / "git"
    program.write_text(script)
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    done = subprocess.run([sys.executable, "-c", code], input=sent, capture_output=True, check=True, text=True)

    assert done.stdout.strip() == str(b"")


def is_kept_raw(text: str) -> bool:
    try:
        return parse_directive(f"text={text}") == Directive(prefix=None, start=text, end=None, suffix=None)
    except Refusal:
        return False


@pytest.mark.parametrize(
    ("tool", "parameter", "white_space", "around"), [("mark", "directives", "white space", "a{}41")]
)
def test_the_directives_text_lists_the_characters_to_percent_encode(
    tool: str, parameter: str, white_space: str, around: str
) -> None:
    """
    Arrange: the single characters in backticks in the text of the directives parameter, and each printable ASCII
    character raw between two hexadecimal digits, so that a raw percent sign changes the text.
    Act: parse a Text Directive that has each text raw as its start term.
    Assert: the characters whose text is refused or read as another text are white space and the ones in backticks.
    """
    listed = read_parameter_text(tool, parameter)
    named = {one or other for one, other in re.findall(r"`` (`) ``|`([^`])`", listed)}

    refused = {each for each in string.printable if not is_kept_raw(around.format(each))}

    assert white_space in listed
    assert refused == named | set(string.whitespace)


@pytest.mark.parametrize(
    ("wrong", "error"),
    [
        pytest.param("atlas_range_max: 0\n", BadSettings, id="value"),
        pytest.param("atlas_rage_max: 5\n", BadSettings, id="key"),
        pytest.param("a: 1\nb: [\n", yaml.YAMLError, id="yaml"),
    ],
)
def test_a_wrong_settings_file_stops_the_start(tmp_path: Path, wrong: str, error: type[Exception]) -> None:
    """
    Arrange: a settings file with a wrong value, key or line.
    Act: build the server with Data Atlas.
    Assert: it raises the error of the settings file or of the YAML parser.
    """
    settings = ServerSettings(data_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))
    find_settings_file(settings).write_text(wrong)

    with pytest.raises(error):
        build_server(settings)


@pytest.mark.parametrize(
    ("file", "text", "change", "expected"),
    [("a.txt", "one two", {"atlas_range_max": 3}, '"text":"one"')],
)
def test_a_changed_setting_is_used_after_a_restart(
    tmp_path: Path, file: str, text: str, change: dict[str, object], expected: str
) -> None:
    """
    Arrange: a file that fits in one range of the default size, and a server that made the range size smaller with
    update_settings.
    Act: start a new server, survey the file and lease a range.
    Assert: the range has the new size.
    """
    source = tmp_path / "source"
    source.mkdir()
    (source / file).write_text(text)
    settings = ServerSettings(data_dir=tmp_path / "data", tool_groups=frozenset({ToolGroup.atlas}))

    async def change_setting() -> None:
        async with Client(build_server(settings)) as client:
            await client.call_tool("update_settings", change)

    async def lease_range() -> str:
        async with Client(build_server(settings)) as client:
            await client.call_tool("atlas_list_inventory", {"location": str(source)})
            return join_text((await client.call_tool("atlas_lease_range", {})).content)

    asyncio.run(change_setting())
    leased = asyncio.run(lease_range())

    assert expected in leased


def list_commands(hook: JsonValue) -> list[list[str]]:
    match hook:
        case {"command": str(program), "args": list(args)}:
            return [[program, *(str(arg) for arg in args)]]
        case {"bash": str(bash), "powershell": str(powershell)}:
            return [shlex.split(bash), shlex.split(powershell)]
        case dict():
            return [command for each in hook.values() for command in list_commands(each)]
        case list():
            return [command for each in hook for command in list_commands(each)]
        case _:
            return []


@pytest.mark.parametrize("folder", ["server"])
@pytest.mark.parametrize(
    ("harness", "roots"),
    [
        ("claude-code", ["${CLAUDE_PLUGIN_ROOT}"]),
        ("copilot", ["$COPILOT_PLUGIN_ROOT", "$env:COPILOT_PLUGIN_ROOT"]),
    ],
)
def test_the_start_hooks_install_the_server(repo_root: Path, harness: str, roots: list[str], folder: str) -> None:
    """
    Arrange: the start hooks of one harness.
    Act: read their commands and split each shell line into words.
    Assert: the only command in each shell is the sync command for the server folder of the plugin.
    """
    catalog = repo_root / "catalog"
    [hooks] = [each.server_hooks for each in load_harnesses(catalog) if each.name == harness and each.server_hooks]

    commands = list_commands(TypeAdapter(JsonValue).validate_python(render_hooks(create_environment(catalog), hooks)))

    assert commands == [[*build_sync_command(), f"{root}/{folder}"] for root in roots]
