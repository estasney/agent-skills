import asyncio
import json
import re
import string
import sys
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from mcp.types import ContentBlock, TextContent, ToolListChangedNotification

from agent_skills_mcp.atlas import provider
from agent_skills_mcp.atlas.install import failure
from agent_skills_mcp.atlas.provider import AtlasProvider, atlas_tool_names
from agent_skills_mcp.atlas.proxy import atlas_command, atlas_variables, build_atlas_proxy
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from data_atlas import mcp
from data_atlas.directives import BadDirective, Directive, directive
from data_atlas.ranges import lease_seconds, range_max
from data_atlas.store import trigram_threshold
from skillbuild.build import bundle_groups, load_harnesses, load_hooks, server_projects
from skillbuild.models import ServerUse


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def probe(tmp_path: Path) -> Path:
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
    return script


def shown(content: list[ContentBlock]) -> str:
    texts: list[str] = []
    for block in content:
        match block:
            case TextContent(text=text):
                texts.append(text)
            case _:
                pass
    return " ".join(texts)


@pytest.mark.parametrize(
    ("group", "folder", "wanted", "unwanted"),
    [
        (
            ToolGroup.atlas,
            "server/atlas/data-atlas",
            ["pyproject.toml", "uv.lock", "src/data_atlas/mcp.py", "src/data_atlas/inventory.py"],
            "__pycache__",
        )
    ],
)
def test_atlas_group_copies_the_library(
    repo_root: Path, tmp_path: Path, group: ToolGroup, folder: str, wanted: list[str], unwanted: str
) -> None:
    """
    Arrange: a plugin that turns on the atlas tool group.
    Act: copy the bundles of its tool groups.
    Assert: the Data Atlas project is copied with its lock file and sources, and without compiled files.
    """
    bundle_groups(repo_root / "catalog", ServerUse(tool_groups=[group]), tmp_path)

    root = tmp_path / folder
    assert [name for name in wanted if not (root / name).exists()] == []
    assert not list(root.rglob(unwanted))


@pytest.mark.parametrize(("group", "folder"), [(ToolGroup.handoffs, "server/atlas")])
def test_other_groups_copy_no_library(repo_root: Path, tmp_path: Path, group: ToolGroup, folder: str) -> None:
    """
    Arrange: a plugin that turns on a tool group other than atlas.
    Act: copy the bundles of its tool groups.
    Assert: there is no Data Atlas folder.
    """
    bundle_groups(repo_root / "catalog", ServerUse(tool_groups=[group]), tmp_path)

    assert not (tmp_path / folder).exists()


@pytest.mark.parametrize(("program", "option", "script"), [("uv", "--frozen", "data-atlas-mcp")])
def test_atlas_command_runs_the_locked_project(repo_root: Path, program: str, option: str, script: str) -> None:
    """
    Arrange: the folder of the Data Atlas project.
    Act: build the command that starts its server.
    Assert: uv runs data-atlas-mcp in that folder from the lock file.
    """
    root = repo_root / "data-atlas"

    command = atlas_command(root)

    assert (command[0], command[-1]) == (program, script)
    assert {option, str(root)} <= set(command)


def test_the_stand_in_tools_have_the_names_of_the_data_atlas_tools() -> None:
    """
    Arrange: the Data Atlas server in this process.
    Act: list its tools.
    Assert: the stand-in names are the same.
    """

    async def listed() -> list[str]:
        async with Client(mcp.server()) as client:
            return [tool.name for tool in await client.list_tools()]

    assert sorted(asyncio.run(listed())) == sorted(atlas_tool_names())


def answer(server: FastMCP, tool: str) -> tuple[list[str], bool, str]:
    async def call() -> tuple[list[str], bool, str]:
        async with Client(server) as client:
            names = [each.name for each in await client.list_tools()]
            result = await client.call_tool(tool, {}, raise_on_error=False)
            return names, result.is_error, shown(result.content)

    return asyncio.run(call())


@pytest.mark.parametrize(("tool", "said"), [("atlas_status", "its files are missing from")])
def test_missing_files_are_reported_by_every_listed_tool(tmp_path: Path, tool: str, said: str) -> None:
    """
    Arrange: a server with the atlas group whose Data Atlas folder has no project.
    Act: list the tools and call one.
    Assert: every Data Atlas tool is listed, and the call is an error that says the files are missing.
    """
    settings = ServerSettings(data_dir=tmp_path, atlas_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))

    names, failed, text = answer(build_server(settings), tool)

    assert {f"atlas_{name}" for name in atlas_tool_names()} <= set(names)
    assert failed
    assert said in text


@pytest.mark.parametrize(
    ("project", "started", "failed"),
    [
        pytest.param(
            '[project]\nname = "data-atlas"\nversion = "0"\n',
            "The install has started",
            "could not be installed: error: Unable to find lockfile",
            id="no-lock-file",
        )
    ],
)
def test_a_failed_install_is_reported_with_its_reason(tmp_path: Path, project: str, started: str, failed: str) -> None:
    """
    Arrange: a Data Atlas project that uv cannot install, because it has no lock file.
    Act: ask for the reason, wait for the install to end, and ask again.
    Assert: first the install has started, then the reason holds uv's error.
    """
    (tmp_path / "pyproject.toml").write_text(project)
    atlas = AtlasProvider(tmp_path, atlas_command(tmp_path), dict, tmp_path / "data" / "install.log")

    first = atlas.missing()
    assert atlas.install is not None
    atlas.install.wait()
    second = atlas.missing()

    assert first is not None
    assert second is not None
    assert started in first
    assert failed in second


def own_server(root: Path) -> list[str]:
    return [sys.executable, "-c", "from data_atlas.mcp import main; main()"]


def installed(root: Path) -> bool:
    return root.is_dir()


@pytest.mark.parametrize(
    ("code", "said"),
    [
        pytest.param(
            "import no_such_module",
            "Data Atlas did not start: ModuleNotFoundError: No module named 'no_such_module'",
            id="import-error",
        )
    ],
)
@pytest.mark.parametrize("tool", ["status"])
def test_a_server_that_does_not_start_is_reported_with_its_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, said: str, tool: str
) -> None:
    """
    Arrange: an installed Data Atlas whose server ends with a Python error.
    Act: list the tools and call one.
    Assert: every tool is listed, and the call is an error that holds the Python error.
    """
    (tmp_path / "pyproject.toml").touch()
    monkeypatch.setattr(provider, "atlas_installed", installed)
    atlas = AtlasProvider(tmp_path, [sys.executable, "-c", code], dict, tmp_path / "install.log")

    names, failed, text = answer(FastMCP("outer", providers=[atlas]), tool)

    assert sorted(names) == sorted(atlas_tool_names())
    assert failed
    assert said in text


@pytest.mark.parametrize(
    ("code", "tool", "stood_in", "said", "notice"),
    [
        (
            "from data_atlas.mcp import main; main()",
            "status",
            "not installed yet",
            "inventory_list has written",
            "notifications/tools/list_changed",
        )
    ],
)
def test_the_tools_work_once_the_install_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, tool: str, stood_in: str, said: str, notice: str
) -> None:
    """
    Arrange: a client that listed the stand-in tools while Data Atlas was not installed, and then the install ended.
    Act: call a tool.
    Assert: Data Atlas itself answers, and the client is told that the tool list changed.
    """
    (tmp_path / "pyproject.toml").touch()
    ready: list[Path] = []
    told: list[str] = []

    def in_ready(root: Path) -> bool:
        return root in ready

    def no_install(root: Path, log: Path) -> None:
        return None

    async def heard(message: object) -> None:
        match message:
            case ToolListChangedNotification():
                told.append(message.method)
            case _:
                pass

    monkeypatch.setattr(provider, "atlas_installed", in_ready)
    monkeypatch.setattr(provider, "start_atlas_install", no_install)
    variables = {"DATA_ATLAS_DATABASE": str(tmp_path / "atlas.sqlite3")}
    atlas = AtlasProvider(tmp_path, [sys.executable, "-c", code], lambda: variables, tmp_path / "install.log")

    async def call() -> tuple[str | None, str]:
        async with Client(FastMCP("outer", providers=[atlas]), message_handler=heard) as client:
            before = next(each.description for each in await client.list_tools() if each.name == tool)
            ready.append(tmp_path)
            result = await client.call_tool(tool, {}, raise_on_error=False)
            return before, shown(result.content)

    before, text = asyncio.run(call())

    assert before is not None
    assert stood_in in before
    assert said in text
    assert told == [notice]


@pytest.mark.parametrize(
    ("groups", "projects"),
    [
        pytest.param([ToolGroup.atlas], ["server", "server/atlas/data-atlas"], id="atlas"),
        pytest.param([ToolGroup.handoffs], ["server"], id="handoffs"),
    ],
)
@pytest.mark.parametrize("harness", ["claude-code", "copilot"])
def test_the_start_hooks_install_every_bundled_project(
    repo_root: Path, groups: list[ToolGroup], projects: list[str], harness: str
) -> None:
    """
    Arrange: a plugin that turns on one tool group, on one harness.
    Act: load the harness's start hooks for it.
    Assert: there is one `uv sync` hook for each project the plugin holds, and no placeholder is left.
    """
    catalog = repo_root / "catalog"
    [source] = [
        each.server_hooks.source for each in load_harnesses(catalog) if each.name == harness and each.server_hooks
    ]

    text = json.dumps(load_hooks(catalog / source, server_projects(catalog, ServerUse(tool_groups=groups))))

    assert text.count('"type": "command"') == len(projects)
    assert [name for name in projects if f"PLUGIN_ROOT/{name}" not in text.replace("}", "")] == []
    assert "{project}" not in text


def test_the_atlas_defaults_agree(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: no range size, lease time or trigram threshold in the environment.
    Act: read the defaults of the Data Atlas server.
    Assert: they are the defaults of the user settings.
    """
    for name in atlas_variables(ServerSettings(), UserSettings()):
        monkeypatch.delenv(name, raising=False)

    found = (range_max(), lease_seconds(), trigram_threshold())

    assert found == (
        UserSettings().atlas_range_max,
        UserSettings().atlas_lease_seconds,
        UserSettings().atlas_trigram_threshold,
    )


@pytest.mark.parametrize(
    "wanted",
    [{"HTTPS_PROXY": "http://proxy.invalid:3128", "SSL_CERT_FILE": "/etc/probe/ca.pem", "UV_SYSTEM_CERTS": "1"}],
)
def test_atlas_proxy_passes_the_parent_environment(
    probe: Path, monkeypatch: pytest.MonkeyPatch, wanted: dict[str, str]
) -> None:
    """
    Arrange: proxy and certificate variables in the parent environment.
    Act: start the atlas proxy on a probe server and read the variables inside it.
    Assert: the child sees each value.
    """
    for name, value in wanted.items():
        monkeypatch.setenv(name, value)

    async def seen() -> dict[str, str]:
        async with Client(build_atlas_proxy([sys.executable, str(probe)], {})) as client:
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
    tmp_path: Path, probe: Path, monkeypatch: pytest.MonkeyPatch, chosen: str | None, variable: str, expected: str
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
    monkeypatch.setenv(variable, str(tmp_path / "parent.sqlite3"))
    user_settings = UserSettings(atlas_database=None if chosen is None else chosen.format(tmp_path=tmp_path))
    variables = atlas_variables(ServerSettings(data_dir=data_dir), user_settings)

    async def seen() -> str:
        async with Client(build_atlas_proxy([sys.executable, str(probe)], variables)) as client:
            tool = next(tool.name for tool in await client.list_tools() if tool.name.endswith("probe"))
            return str((await client.call_tool(tool, {"name": variable})).data)

    assert asyncio.run(seen()) == expected.format(tmp_path=tmp_path, data_dir=data_dir)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "atlas_range_max: 250\natlas_lease_seconds: 90\natlas_trigram_threshold: 0.5\n",
            {"DATA_ATLAS_RANGE_MAX": "250", "DATA_ATLAS_LEASE_SECONDS": "90", "DATA_ATLAS_TRIGRAM_THRESHOLD": "0.5"},
            id="chosen",
        ),
        pytest.param(
            "",
            {"DATA_ATLAS_RANGE_MAX": "20000", "DATA_ATLAS_LEASE_SECONDS": "600", "DATA_ATLAS_TRIGRAM_THRESHOLD": "0.3"},
            id="default",
        ),
    ],
)
def test_the_atlas_limits_come_from_the_settings_file(tmp_path: Path, text: str, expected: dict[str, str]) -> None:
    """
    Arrange: a settings file with a range size, a lease time and a trigram threshold, or with none of them.
    Act: build the variables that the atlas server starts with.
    Assert: they hold the values of the file, or the defaults.
    """
    settings = ServerSettings(data_dir=tmp_path)
    settings.settings_file.write_text(text)

    variables = atlas_variables(settings, settings.current_user_settings())

    assert {name: variables[name] for name in expected} == expected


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


@pytest.mark.parametrize(
    ("recorded", "expected"),
    [
        pytest.param(
            "connection_refused.txt",
            "Failed to download `pycparser==3.12`: Connection refused (os error 111)",
            id="no-network",
        ),
        pytest.param(
            "unknown_certificate.txt",
            "Failed to download `packaging==26.4`: invalid peer certificate: UnknownIssuer",
            id="certificate",
        ),
    ],
)
def test_a_failed_download_is_reported_with_its_cause(repo_root: Path, recorded: str, expected: str) -> None:
    """
    Arrange: the text that uv wrote when an install had no network, or met an unknown certificate.
    Act: read the failure from it.
    Assert: it names the package and the innermost cause, and leaves out the hint.
    """
    text = (repo_root / "tests" / "uv_output" / recorded).read_text(encoding="utf-8")

    found = failure(text)

    assert found == expected


@pytest.mark.parametrize(("tool", "answered"), [("atlas_status", "inventory_list has written")])
@pytest.mark.parametrize(
    ("wrong", "said", "repair"),
    [
        pytest.param(
            "atlas_range_max: 20,000\n", 'atlas_range_max: holds "20,000"', {"atlas_range_max": 20000}, id="comma"
        ),
        pytest.param("atlas_range_max: 0\n", "atlas_range_max: holds 0", {"atlas_range_max": 20000}, id="zero"),
        pytest.param(
            "atlas_rage_max: 5\n",
            "atlas_rage_max: holds 5. Problem: This is not a setting",
            {"remove": ["atlas_rage_max"]},
            id="key",
        ),
        pytest.param("a: 1\nb: [\n", "line 3 is not valid YAML", {"atlas_range_max": 20000}, id="yaml"),
        pytest.param("- a\n", "one `key: value` line", {"atlas_range_max": 20000}, id="list"),
    ],
)
def test_a_wrong_settings_file_is_reported_and_can_be_repaired(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    answered: str,
    wrong: str,
    said: str,
    repair: dict[str, object],
) -> None:
    """
    Arrange: a settings file with a wrong value, key or line, and an installed Data Atlas.
    Act: start the server, call a Data Atlas tool and get_settings, repair the file with update_settings, and call the
    Data Atlas tool again.
    Assert: every tool is listed, both calls name the wrong key or line, and after the repair Data Atlas itself answers.
    """
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "settings.yaml").write_text(wrong)
    monkeypatch.setattr(provider, "atlas_installed", installed)
    monkeypatch.setattr(provider, "atlas_command", own_server)
    settings = ServerSettings(data_dir=tmp_path, atlas_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))

    async def call() -> tuple[set[str], list[str]]:
        async with Client(build_server(settings)) as client:

            async def text(name: str, arguments: dict[str, object]) -> str:
                result = await client.call_tool(name, arguments, raise_on_error=False)
                return shown(result.content)

            names = {each.name for each in await client.list_tools()}
            return names, [
                await text(tool, {}),
                await text("get_settings", {}),
                await text("update_settings", repair),
                await text(tool, {}),
            ]

    names, (first, report, _, last) = asyncio.run(call())

    assert {"get_settings", "update_settings", *(f"atlas_{name}" for name in atlas_tool_names())} <= names
    assert said in first
    assert said in report
    assert answered in last


@pytest.mark.parametrize(("line", "error"), [("x = load()", "ValueError: no table")])
def test_a_crash_is_reported_with_its_error_only(line: str, error: str) -> None:
    """
    Arrange: a Python traceback that shows a source line.
    Act: read the failure from it.
    Assert: it is the error, without the source line.
    """
    text = f'Traceback (most recent call last):\n  File "a.py", line 1, in <module>\n    {line}\n{error}\n'

    assert failure(text) == error
