import asyncio
import re
import string
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastmcp import Client

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.extraction.directives import Directive, parse_directive
from agent_skills_mcp.atlas.settings import build_settings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup, get_settings
from skillbuild.build import build
from tests.atlas.tools import read_parameter_text
from tests.conftest import ToolCaller


@pytest.fixture(name="built", scope="module")
def build_plugins(pytestconfig: pytest.Config, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("built")
    build(pytestconfig.rootpath, out)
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
        "groups = frozenset({ToolGroup(sys.argv[2])})\n"
        "server.build_server(ServerSettings(data_dir=Path(sys.argv[1]), tool_groups=groups))\n"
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
    settings.settings_file.write_text(chosen.format(tmp_path=tmp_path))
    user = settings.current_user_settings()

    found = build_settings(settings.find_atlas_database(user), user)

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
    settings.settings_file.write_text(text)
    user = settings.current_user_settings()

    found = build_settings(settings.find_atlas_database(user), user)

    assert {name: getattr(found, name) for name in expected} == expected


@pytest.fixture(name="uncached")
def clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("uncached")
@pytest.mark.parametrize(
    ("arguments", "expected"),
    [(["agent-skills-mcp", "--tool-groups=atlas,handoffs"], frozenset({ToolGroup.atlas, ToolGroup.handoffs}))],
)
def test_the_command_line_chooses_the_tool_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str], expected: frozenset[ToolGroup]
) -> None:
    """
    Arrange: a command line that names two tool groups, and a data directory in the environment.
    Act: get the server settings.
    Assert: they hold the two tool groups.
    """
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", arguments)

    found = get_settings()

    assert found.tool_groups == expected


@pytest.mark.parametrize(("chosen", "expected"), [("atlas.db", "atlas.db")])
def test_the_settings_report_names_the_atlas_database(
    data_dir: Path, call_tool: ToolCaller, chosen: str, expected: str
) -> None:
    """
    Arrange: a settings file that chooses a database file by a relative path.
    Act: call get_settings.
    Assert: the report gives the path of that file in the data directory.
    """
    (data_dir / "settings.yaml").write_text(f"vexicon: false\natlas_database: {chosen}\n")

    report = call_tool("get_settings", {})

    assert f"atlas_database: {data_dir / expected}" in report.splitlines()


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
    settings = ServerSettings(data_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))

    async def change_setting() -> None:
        async with Client(build_server(settings)) as client:
            await client.call_tool("update_settings", change)

    async def lease_range() -> str:
        async with Client(build_server(settings)) as client:
            await client.call_tool("atlas_list_inventory", {"location": str(source)})
            return str((await client.call_tool("atlas_lease_range", {})).content)

    asyncio.run(change_setting())
    leased = asyncio.run(lease_range())

    assert expected in leased
