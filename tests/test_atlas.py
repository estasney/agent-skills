import asyncio
import json
import re
import shlex
import string
import sys
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from mcp.types import ContentBlock, TextContent, ToolListChangedNotification
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas import build
from agent_skills_mcp.atlas.command import build_atlas_command
from agent_skills_mcp.atlas.install import AtlasInstaller
from agent_skills_mcp.atlas.obstacle import Obstacle
from agent_skills_mcp.atlas.provider import AtlasProvider
from agent_skills_mcp.atlas.proxy import build_atlas_proxy
from agent_skills_mcp.atlas.standin import list_atlas_tool_names
from agent_skills_mcp.atlas.variables import build_atlas_variables
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.user_settings.find import find_settings_file, find_user_settings
from agent_skills_mcp.uv_commands import build_uv_sync
from data_atlas import mcp
from data_atlas.directives import BadDirective, Directive, parse_directive
from data_atlas.tools import read_tool_texts
from skillbuild.bundles import copy_bundles, list_server_projects
from skillbuild.catalog import load_harnesses
from skillbuild.models import ServerUse
from skillbuild.render import create_environment, render_hooks


@pytest.fixture(name="repo_root")
def find_repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture(name="probe")
def write_probe(tmp_path: Path) -> Path:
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


def join_text(content: list[ContentBlock]) -> str:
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
    copy_bundles(repo_root / "catalog", ServerUse(tool_groups=[group]), tmp_path)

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
    copy_bundles(repo_root / "catalog", ServerUse(tool_groups=[group]), tmp_path)

    assert not (tmp_path / folder).exists()


@pytest.mark.parametrize(("program", "option", "script"), [("uv", "--frozen", "data-atlas-mcp")])
def test_atlas_command_runs_the_locked_project(repo_root: Path, program: str, option: str, script: str) -> None:
    """
    Arrange: the folder of the Data Atlas project.
    Act: build the command that starts its server.
    Assert: uv runs data-atlas-mcp in that folder from the lock file.
    """
    root = repo_root / "data-atlas"

    command = build_atlas_command(root)

    assert (command[0], command[-1]) == (program, script)
    assert {option, str(root)} <= set(command)


def test_the_stand_in_tools_have_the_names_of_the_data_atlas_tools() -> None:
    """
    Arrange: the Data Atlas server in this process.
    Act: list its tools.
    Assert: the stand-in names are the same.
    """

    async def list_names() -> list[str]:
        async with Client(mcp.build_server()) as client:
            return [tool.name for tool in await client.list_tools()]

    assert sorted(asyncio.run(list_names())) == sorted(list_atlas_tool_names())


def call_server(server: FastMCP, tool: str) -> tuple[list[str], bool, str]:
    async def call() -> tuple[list[str], bool, str]:
        async with Client(server) as client:
            names = [each.name for each in await client.list_tools()]
            result = await client.call_tool(tool, {}, raise_on_error=False)
            return names, result.is_error, join_text(result.content)

    return asyncio.run(call())


@pytest.mark.parametrize(("tool", "said"), [("atlas_status", "Its files are missing from")])
def test_missing_files_are_reported_by_every_listed_tool(tmp_path: Path, tool: str, said: str) -> None:
    """
    Arrange: a server with the atlas group whose Data Atlas folder has no project.
    Act: list the tools and call one.
    Assert: every Data Atlas tool is listed, and the call is an error that says the files are missing.
    """
    settings = ServerSettings(data_dir=tmp_path, atlas_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))

    names, failed, text = call_server(build_server(settings), tool)

    assert {f"atlas_{name}" for name in list_atlas_tool_names()} <= set(names)
    assert failed
    assert said in text


def build_installer(root: Path) -> AtlasInstaller:
    settings = ServerSettings(data_dir=root / "data")
    return AtlasInstaller(root, settings.data_dir / settings.atlas_install_log, settings.atlas_check_seconds)


@pytest.mark.parametrize(
    ("project", "started", "failed", "said"),
    [
        pytest.param(
            '[project]\nname = "data-atlas"\nversion = "0"\n',
            "In the install check, uv ended with exit code",
            "could not be installed. uv ended with exit code",
            "error: Unable to find lockfile",
            id="no-lock-file",
        )
    ],
)
def test_a_failed_install_is_reported_with_its_exit_code_log_and_output(
    tmp_path: Path, project: str, started: str, failed: str, said: str
) -> None:
    """
    Arrange: a Data Atlas project that uv cannot install, because it has no lock file.
    Act: ask for the problem, wait for the install to end, and ask again.
    Assert: first the install has started, then the reason holds the exit code and the log, and the reply holds the
    text of the log unedited.
    """
    (tmp_path / "pyproject.toml").write_text(project)
    installer = build_installer(tmp_path)

    first = installer.find_install_problem()
    assert installer.process is not None
    installer.process.wait()
    second = installer.find_install_problem()

    assert first is not None
    assert second is not None
    assert started in first.reason
    assert failed in second.reason
    assert str(installer.log) in second.reason
    assert said in second.output
    assert second.output == installer.log.read_text()


@pytest.mark.parametrize(
    ("script", "seconds", "said"),
    [
        pytest.param(None, 10, "uv is not installed or not on the PATH", id="missing"),
        pytest.param("exec sleep 5", 0.1, "uv did not end within 0.1 seconds", id="timeout"),
        pytest.param("exit 7", 10, "uv ended with exit code 7", id="exit-code"),
    ],
)
def test_the_install_check_says_why_it_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str | None, seconds: float, said: str
) -> None:
    """
    Arrange: a PATH with no uv, with one that does not end in time, or with one that ends with an exit code.
    Act: ask for the install problem.
    Assert: the reason names the cause.
    """
    programs = tmp_path / "bin"
    programs.mkdir()
    if script is not None:
        (programs / "uv").write_text(f"#!/bin/sh\nPATH=/usr/bin:/bin\n{script}\n")
        (programs / "uv").chmod(0o755)
    monkeypatch.setenv("PATH", str(programs))
    installer = AtlasInstaller(tmp_path, tmp_path / "install.log", seconds)

    problem = installer.find_install_problem()

    assert problem is not None
    assert said in problem.reason


def build_own_command(root: Path) -> list[str]:
    return [sys.executable, "-c", "from data_atlas.mcp import run_server; run_server()"]


def report_installed(installer: AtlasInstaller) -> None:
    return None


@pytest.mark.parametrize(
    ("code", "said"),
    [
        pytest.param(
            "import no_such_module",
            ["Data Atlas did not start.", "exit code 1", "ModuleNotFoundError: No module named 'no_such_module'"],
            id="import-error",
        )
    ],
)
@pytest.mark.parametrize("tool", ["status"])
def test_a_server_that_does_not_start_is_reported_with_its_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, said: list[str], tool: str
) -> None:
    """
    Arrange: an installed Data Atlas whose server ends with a Python error.
    Act: list the tools and call one.
    Assert: every tool is listed, and the call is an error that holds the exit code and the Python error.
    """
    (tmp_path / "pyproject.toml").touch()
    monkeypatch.setattr(AtlasInstaller, "find_install_problem", report_installed)
    atlas = AtlasProvider(
        [sys.executable, "-c", code], dict, build_installer(tmp_path), ServerSettings().atlas_start_seconds
    )

    names, failed, text = call_server(FastMCP("outer", providers=[atlas]), tool)

    assert sorted(names) == sorted(list_atlas_tool_names())
    assert failed
    assert [each for each in said if each not in text] == []


@pytest.mark.parametrize(
    ("code", "tool", "stood_in", "said", "notice"),
    [
        (
            "from data_atlas.mcp import run_server; run_server()",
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

    def report_progress(installer: AtlasInstaller) -> Obstacle | None:
        return None if installer.root in ready else Obstacle(stood_in)

    async def record_message(message: object) -> None:
        match message:
            case ToolListChangedNotification():
                told.append(message.method)
            case _:
                pass

    monkeypatch.setattr(AtlasInstaller, "find_install_problem", report_progress)
    variables = build_atlas_variables(ServerSettings(data_dir=tmp_path), UserSettings())
    atlas = AtlasProvider(
        [sys.executable, "-c", code], lambda: variables, build_installer(tmp_path), ServerSettings().atlas_start_seconds
    )

    async def call() -> tuple[str | None, str]:
        async with Client(FastMCP("outer", providers=[atlas]), message_handler=record_message) as client:
            before = next(each.description for each in await client.list_tools() if each.name == tool)
            ready.append(tmp_path)
            result = await client.call_tool(tool, {}, raise_on_error=False)
            return before, join_text(result.content)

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
    Assert: there is one `uv sync` hook for each project the plugin holds, and no other hook.
    """
    catalog = repo_root / "catalog"
    [source] = [
        each.server_hooks.source for each in load_harnesses(catalog) if each.name == harness and each.server_hooks
    ]

    text = json.dumps(
        render_hooks(create_environment(catalog), source, list_server_projects(catalog, ServerUse(tool_groups=groups)))
    )

    assert text.count('"type": "command"') == len(projects)
    assert [name for name in projects if f"PLUGIN_ROOT/{name}" not in text.replace("}", "")] == []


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

    async def read_variables() -> dict[str, str]:
        async with Client(build_atlas_proxy([sys.executable, str(probe)], {})) as client:
            tool = next(tool.name for tool in await client.list_tools() if tool.name.endswith("probe"))
            return {name: str((await client.call_tool(tool, {"name": name})).data) for name in wanted}

    assert asyncio.run(read_variables()) == wanted


@pytest.mark.parametrize(
    ("chosen", "variable", "expected"),
    [
        pytest.param({}, "DATA_ATLAS_DATABASE", "{data_dir}/data-atlas.sqlite3", id="default"),
        pytest.param({"atlas_database": None}, "DATA_ATLAS_DATABASE", "{data_dir}/data-atlas.sqlite3", id="null"),
        pytest.param(
            {"atlas_database": "{tmp_path}/elsewhere/atlas.db"},
            "DATA_ATLAS_DATABASE",
            "{tmp_path}/elsewhere/atlas.db",
            id="absolute",
        ),
        pytest.param({"atlas_database": "atlas.db"}, "DATA_ATLAS_DATABASE", "{data_dir}/atlas.db", id="relative"),
        pytest.param(
            {"atlas_database": "sub/atlas.db"}, "DATA_ATLAS_DATABASE", "{data_dir}/sub/atlas.db", id="relative-folder"
        ),
    ],
)
def test_atlas_proxy_sets_the_database(
    tmp_path: Path,
    probe: Path,
    monkeypatch: pytest.MonkeyPatch,
    chosen: dict[str, str | None],
    variable: str,
    expected: str,
) -> None:
    """
    Arrange: atlas_database unset, null, absolute or relative in the user settings, DATA_ATLAS_DATABASE set to another file
    in the parent environment, and a working directory other than the data directory.
    Act: start the atlas proxy on a probe server and read DATA_ATLAS_DATABASE inside it.
    Assert: the child sees an absolute path: the chosen file, a relative choice under the data directory, or
    data-atlas.sqlite3 in the data directory when unset or null.
    """
    data_dir = tmp_path / "data"
    elsewhere = tmp_path / "project"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv(variable, str(tmp_path / "parent.sqlite3"))
    user_settings = UserSettings.model_validate(
        {name: None if path is None else path.format(tmp_path=tmp_path) for name, path in chosen.items()}
    )
    variables = build_atlas_variables(ServerSettings(data_dir=data_dir), user_settings)

    async def read_variable() -> str:
        async with Client(build_atlas_proxy([sys.executable, str(probe)], variables)) as client:
            tool = next(tool.name for tool in await client.list_tools() if tool.name.endswith("probe"))
            return str((await client.call_tool(tool, {"name": variable})).data)

    assert asyncio.run(read_variable()) == expected.format(tmp_path=tmp_path, data_dir=data_dir)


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
    find_settings_file(settings).write_text(text)

    variables = build_atlas_variables(settings, find_user_settings(settings))

    assert {name: variables[name] for name in expected} == expected


def is_kept_raw(text: str) -> bool:
    try:
        return parse_directive(f"text={text}") == Directive(prefix=None, start=text, end=None, suffix=None)
    except BadDirective:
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
    listed = read_tool_texts().find_tool(tool).parameters[parameter]
    named = {one or other for one, other in re.findall(r"`` (`) ``|`([^`])`", listed)}

    refused = {each for each in string.printable if not is_kept_raw(around.format(each))}

    assert white_space in listed
    assert refused == named | set(string.whitespace)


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
    monkeypatch.setattr(AtlasInstaller, "find_install_problem", report_installed)
    monkeypatch.setattr(build, "build_atlas_command", build_own_command)
    settings = ServerSettings(data_dir=tmp_path, atlas_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))

    async def call() -> tuple[set[str], list[str]]:
        async with Client(build_server(settings)) as client:

            async def read_reply(name: str, arguments: dict[str, object]) -> str:
                result = await client.call_tool(name, arguments, raise_on_error=False)
                return join_text(result.content)

            names = {each.name for each in await client.list_tools()}
            return names, [
                await read_reply(tool, {}),
                await read_reply("get_settings", {}),
                await read_reply("update_settings", repair),
                await read_reply(tool, {}),
            ]

    names, (first, report, _, last) = asyncio.run(call())

    assert {"get_settings", "update_settings", *(f"atlas_{name}" for name in list_atlas_tool_names())} <= names
    assert said in first
    assert said in report
    assert answered in last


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
def test_the_start_hooks_and_the_server_install_with_the_same_command(
    repo_root: Path, harness: str, roots: list[str], folder: str
) -> None:
    """
    Arrange: the start hooks of one harness for one project.
    Act: read their commands.
    Assert: each one is the command that the server builds for that project.
    """
    catalog = repo_root / "catalog"
    [source] = [
        each.server_hooks.source for each in load_harnesses(catalog) if each.name == harness and each.server_hooks
    ]

    commands = list_commands(
        TypeAdapter(JsonValue).validate_python(render_hooks(create_environment(catalog), source, [folder]))
    )

    assert commands == [build_uv_sync(Path(root) / folder) for root in roots]


@pytest.mark.parametrize(("tool", "said"), [("atlas_status", "started without --atlas-dir")])
def test_a_server_without_the_atlas_folder_says_so(tmp_path: Path, tool: str, said: str) -> None:
    """
    Arrange: a server with the atlas group and no Data Atlas folder.
    Act: list the tools and call one.
    Assert: every Data Atlas tool is listed, and the call is an error that names the missing argument.
    """
    settings = ServerSettings(data_dir=tmp_path, tool_groups=frozenset({ToolGroup.atlas}))

    names, failed, text = call_server(build_server(settings), tool)

    assert {f"atlas_{name}" for name in list_atlas_tool_names()} <= set(names)
    assert failed
    assert said in text
