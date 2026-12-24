import asyncio
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server import create_proxy
from fastmcp.server.middleware import Middleware
from fastmcp.server.providers.proxy import FastMCPProxy
from mcp.types import TextContent

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.processes import Ended, Outcome
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.tools.update_settings import build_settings_file_tools
from agent_skills_mcp.user_settings.errors import BadRemoval, BadSettings
from agent_skills_mcp.user_settings.find import find_settings_file, find_user_settings
from agent_skills_mcp.user_settings.groups import list_group_settings
from agent_skills_mcp.user_settings.load import load_user_settings
from agent_skills_mcp.user_settings.save import save_user_settings
from agent_skills_mcp.vexicon import mount, proxy
from agent_skills_mcp.vexicon.command import VexiconCommand, build_vexicon_command
from agent_skills_mcp.vexicon.install import create_vexicon_folders
from agent_skills_mcp.vexicon.paths import build_vexicon_paths
from tests.replies import join_text

type ToolCaller = Callable[[str, Mapping[str, object]], str]


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    """
    Arrange: a data directory with no settings file.
    Act: load the settings.
    Assert: every value is the default.
    """
    settings = load_user_settings(tmp_path / "settings.yaml", ToolGroup)

    assert settings == UserSettings()


def test_file_overrides_only_the_keys_it_names(tmp_path: Path) -> None:
    """
    Arrange: a settings file that sets the device only.
    Act: load the settings.
    Assert: the device changes and the other values keep their defaults.
    """
    path = tmp_path / "settings.yaml"
    path.write_text("device: cuda\n")

    settings = load_user_settings(path, ToolGroup)

    assert (settings.device, settings.lessons_space) == ("cuda", "lessons")


@pytest.mark.parametrize("text", ["devise: cpu\n", "device: tpu\n"])
def test_unknown_key_or_value_fails(tmp_path: Path, text: str) -> None:
    """
    Arrange: a settings file with a misspelled key or a value outside the allowed set.
    Act: load the settings.
    Assert: validation fails.
    """
    path = tmp_path / "settings.yaml"
    path.write_text(text)

    with pytest.raises(BadSettings):
        load_user_settings(path, ToolGroup)


def test_settings_come_from_pyproject_and_the_environment(
    repo_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Arrange: the server's directory as the working directory, as the MCP config starts it, and AGENT_SKILLS_DATA_DIR set.
    Act: read the server settings.
    Assert: the vexicon pin comes from `[tool.agent-skills-mcp]`, and the data directory follows the variable.
    """
    monkeypatch.chdir(repo_root / "catalog" / "server")
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(tmp_path))

    settings = ServerSettings()

    assert settings.vexicon_requirement is not None
    assert settings.vexicon_requirement.startswith("vexicon[mcp]==")
    assert (settings.data_dir, find_settings_file(settings)) == (tmp_path, tmp_path / "settings.yaml")


def test_get_settings_tool_reports_file_and_values(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a settings file that names a lessons space.
    Act: call get_settings.
    Assert: the record shows the file path and the value from the file.
    """
    (data_dir / "settings.yaml").write_text("lessons_space: notes\nvexicon: false\n")

    report = call_tool("get_settings", {})

    assert f"settings_file: {data_dir / 'settings.yaml'}" in report.splitlines()
    assert "  lessons_space: notes" in report.splitlines()


def test_update_settings_changes_only_the_keys_given(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a settings file that turns vexicon off.
    Act: call update_settings with a lessons space and an embedding model.
    Assert: the file keeps vexicon off and holds the new values, and the device keeps its default.
    """
    call_tool("update_settings", {"lessons_space": "notes", "embedding_repo_id": "org/model"})

    settings = load_user_settings(data_dir / "settings.yaml", ToolGroup)

    assert (settings.vexicon, settings.lessons_space, settings.embedding_repo_id, settings.device) == (
        False,
        "notes",
        "org/model",
        "auto",
    )


def test_update_settings_without_values_changes_nothing(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a settings file that turns vexicon off.
    Act: call update_settings with no values.
    Assert: the tool fails, and the file is the same.
    """
    before = (data_dir / "settings.yaml").read_text()

    with pytest.raises(ToolError, match="No setting given"):
        call_tool("update_settings", {})

    assert (data_dir / "settings.yaml").read_text() == before


def test_save_keeps_an_invalid_file(tmp_path: Path) -> None:
    """
    Arrange: a settings file with a misspelled key.
    Act: save a lessons space.
    Assert: validation fails and the file is the same.
    """
    path = tmp_path / "settings.yaml"
    path.write_text("devise: cpu\n")

    with pytest.raises(BadSettings):
        save_user_settings(path, {"lessons_space": "notes"}, (), ToolGroup)

    assert path.read_text() == "devise: cpu\n"


def test_harness_settings_replace_the_file(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: a settings file with one lessons space, and the harness env with another.
    Act: list the tools and call get_settings.
    Assert: the harness's space wins, no settings file is shown, and update_settings is absent.
    """
    (data_dir / "settings.yaml").write_text("vexicon: false\nlessons_space: from-file\n")
    monkeypatch.setenv("AGENT_SKILLS_USER_SETTINGS__LESSONS_SPACE", "from-harness")
    monkeypatch.setenv("AGENT_SKILLS_USER_SETTINGS__VEXICON", "false")

    async def call() -> tuple[list[str], str]:
        async with Client(build_server(ServerSettings(data_dir=data_dir))) as client:
            names = sorted(tool.name for tool in await client.list_tools())
            result = await client.call_tool("get_settings", {})
            match result.content[0]:
                case TextContent(text=text):
                    return names, text
                case other:
                    raise TypeError(f"expected text content, got {type(other).__name__}")

    names, report = asyncio.run(call())

    assert "update_settings" not in names
    assert "  lessons_space: from-harness" in report.splitlines()
    assert not any(line.startswith(f"settings_file: {data_dir}") for line in report.splitlines())


def test_empty_harness_value_keeps_the_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """
    Arrange: the harness passes a lessons space and an empty device.
    Act: read the server settings.
    Assert: the space comes from the harness and the device keeps its default.
    """
    monkeypatch.setenv("AGENT_SKILLS_USER_SETTINGS__LESSONS_SPACE", "notes")
    monkeypatch.setenv("AGENT_SKILLS_USER_SETTINGS__DEVICE", "")

    settings = find_user_settings(ServerSettings(data_dir=tmp_path))

    assert (settings.lessons_space, settings.device) == ("notes", "auto")


def list_tool_names(data_dir: Path, vexicon_requirement: str, tool_groups: frozenset[ToolGroup]) -> list[str]:
    async def call() -> list[str]:
        settings = ServerSettings(data_dir=data_dir, vexicon_requirement=vexicon_requirement, tool_groups=tool_groups)
        async with Client(build_server(settings)) as client:
            return sorted(tool.name for tool in await client.list_tools())

    return asyncio.run(call())


def test_vexicon_setting_off_mounts_nothing(data_dir: Path) -> None:
    """
    Arrange: a settings file that turns vexicon off.
    Act: list the server's tools.
    Assert: only the server's own tools are listed.
    """
    names = list_tool_names(data_dir, "vexicon[mcp]==0.0.0", frozenset({ToolGroup.handoffs, ToolGroup.vexicon}))

    assert names == ["get_settings", "list_handoffs", "read_handoff", "save_handoff", "update_settings"]


def test_vexicon_that_cannot_start_leaves_other_tools(tmp_path: Path) -> None:
    """
    Arrange: vexicon pinned to a local path that does not exist, so uvx fails without the network.
    Act: list the server's tools.
    Assert: the server's own tools are still listed, and the vexicon data directory exists.
    """
    names = list_tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.handoffs, ToolGroup.vexicon}))

    assert names == ["get_settings", "list_handoffs", "read_handoff", "save_handoff", "update_settings"]
    assert (tmp_path / "vexicon").is_dir()


def test_vexicon_not_installed_starts_the_install_and_mounts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Arrange: vexicon not in the uv cache, and the install recorded instead of run.
    Act: list the server's tools.
    Assert: the install starts once for the pinned release, and only the server's own tools are listed.
    """
    started: list[str] = []

    def report_not_installed(command: VexiconCommand, seconds: float) -> Outcome:
        return Ended(command.requirement, 1)

    def record_start(command: VexiconCommand) -> None:
        started.append(command.requirement)

    monkeypatch.setattr(mount, "check_vexicon_install", report_not_installed)
    monkeypatch.setattr(mount, "start_vexicon_install", record_start)

    names = list_tool_names(tmp_path, "vexicon[mcp]==0.0.0", frozenset({ToolGroup.vexicon}))

    assert started == ["vexicon[mcp]==0.0.0"]
    assert names == ["get_settings", "update_settings"]


def test_tool_groups_select_the_tools(tmp_path: Path) -> None:
    """
    Arrange: vexicon pinned to a local path that does not exist, and only the vexicon group turned on.
    Act: list the server's tools.
    Assert: the handoff tools are absent, get_settings is present, and the vexicon data directory exists.
    """
    names = list_tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.vexicon}))

    assert names == ["get_settings", "update_settings"]
    assert (tmp_path / "vexicon").is_dir()


def test_handoffs_group_alone_does_not_start_vexicon(tmp_path: Path) -> None:
    """
    Arrange: a data directory with vexicon on in the settings, and only the handoffs group turned on.
    Act: list the server's tools.
    Assert: the handoff tools are listed without update_settings, and no vexicon data directory is created.
    """
    names = list_tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.handoffs}))

    assert names == ["get_settings", "list_handoffs", "read_handoff", "save_handoff"]
    assert not (tmp_path / "vexicon").exists()


@pytest.mark.parametrize(
    ("variables", "expected"),
    [
        pytest.param({}, ("home", ".cache", "huggingface", "hub"), id="default"),
        pytest.param({"XDG_CACHE_HOME": "xdg"}, ("xdg", "huggingface", "hub"), id="XDG_CACHE_HOME"),
        pytest.param({"HF_HOME": "hf", "XDG_CACHE_HOME": "xdg"}, ("hf", "hub"), id="HF_HOME"),
        pytest.param({"HF_HUB_CACHE": "hub-cache", "HF_HOME": "hf"}, ("hub-cache",), id="HF_HUB_CACHE"),
    ],
)
def test_vexicon_folders_include_the_hugging_face_cache_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variables: dict[str, str], expected: tuple[str, ...]
) -> None:
    """
    Arrange: a temporary home and the Hugging Face variables of one rule, each a folder below the temporary path.
    Act: create the folders of the vexicon command.
    Assert: the hub cache folder of that rule exists, and the other candidates do not.
    """
    for name in ("HF_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name, folder in variables.items():
        monkeypatch.setenv(name, str(tmp_path / folder))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    settings = ServerSettings(data_dir=tmp_path / "data", vexicon_requirement="vexicon[mcp]==0.0.0")

    paths = build_vexicon_paths(settings)

    create_vexicon_folders(build_vexicon_command("vexicon[mcp]==0.0.0", paths, UserSettings()), paths)

    made = sorted(path.relative_to(tmp_path).parts for path in tmp_path.rglob("hub*") if path.is_dir())
    assert made == [expected]


@pytest.mark.parametrize(
    ("settings_text", "expected"),
    [
        pytest.param("vexicon: false\n", "atlas_database: {data_dir}/data-atlas.sqlite3", id="default"),
        pytest.param(
            "vexicon: false\natlas_database: {data_dir}/chosen.db\n",
            "atlas_database: {data_dir}/chosen.db",
            id="absolute",
        ),
        pytest.param(
            "vexicon: false\natlas_database: chosen.db\n", "atlas_database: {data_dir}/chosen.db", id="relative"
        ),
    ],
)
def test_get_settings_reports_the_atlas_database(
    data_dir: Path, call_tool: ToolCaller, settings_text: str, expected: str
) -> None:
    """
    Arrange: a settings file with no atlas_database, an absolute one or a relative one.
    Act: call get_settings.
    Assert: the record names the absolute database file in use. That is data-atlas.sqlite3 in the data directory when
    unset. A relative value is under the data directory.
    """
    (data_dir / "settings.yaml").write_text(settings_text.format(data_dir=data_dir))

    report = call_tool("get_settings", {})

    assert expected.format(data_dir=data_dir) in report.splitlines()


@pytest.mark.parametrize(
    ("settings_text", "groups", "absent"),
    [pytest.param("vexicon: false\natlas_database: chosen.db\n", frozenset({ToolGroup.vexicon}), "atlas_database: -")],
)
def test_get_settings_leaves_out_the_atlas_database_without_the_atlas_group(
    data_dir: Path, settings_text: str, groups: frozenset[ToolGroup], absent: str
) -> None:
    """
    Arrange: a settings file with an atlas_database, and a server that does not serve the atlas group.
    Act: call get_settings.
    Assert: the record's Data Atlas database is empty and the settings block leaves the key out, since another server
    opens it.
    """
    (data_dir / "settings.yaml").write_text(settings_text)

    async def call() -> str:
        async with Client(build_server(ServerSettings(data_dir=data_dir, tool_groups=groups))) as client:
            result = await client.call_tool("get_settings", {})
            return join_text(result.content)

    report = asyncio.run(call())

    assert absent in report.splitlines()
    assert not any(line.startswith("  atlas_database:") for line in report.splitlines())


@pytest.mark.parametrize(
    ("settings_text", "carried", "shown", "absent"),
    [
        pytest.param(
            "vexicon: false\natlas_database: mine.sqlite3\n",
            {"AGENT_SKILLS_USER_SETTINGS__LESSONS_SPACE": "from-harness"},
            ["  lessons_space: from-harness"],
            ["atlas_database", "vexicon", "device", "embedding_repo_id"],
            id="userconfig",
        )
    ],
)
def test_harness_settings_show_only_the_keys_the_harness_passes(
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    settings_text: str,
    carried: dict[str, str],
    shown: list[str],
    absent: list[str],
) -> None:
    """
    Arrange: a settings file with an atlas_database, and the harness env that passes only a lessons space.
    Act: call get_settings.
    Assert: the settings block shows the lessons space and leaves out every key the harness does not pass.
    """
    (data_dir / "settings.yaml").write_text(settings_text)
    for name, value in carried.items():
        monkeypatch.setenv(name, value)

    async def call() -> str:
        async with Client(build_server(ServerSettings(data_dir=data_dir))) as client:
            result = await client.call_tool("get_settings", {})
            return join_text(result.content)

    lines = asyncio.run(call()).splitlines()

    assert all(line in lines for line in shown)
    assert not any(line.startswith(f"  {name}:") for name in absent for line in lines)


@pytest.mark.parametrize(
    "changes",
    [
        {
            "atlas_database": "mine.sqlite3",
            "atlas_range_max": 250,
            "atlas_lease_seconds": 90,
            "atlas_trigram_threshold": 0.5,
        }
    ],
)
def test_update_settings_saves_the_atlas_settings(
    data_dir: Path, call_tool: ToolCaller, changes: dict[str, object]
) -> None:
    """
    Arrange: a settings file without Data Atlas keys.
    Act: call update_settings with the four Data Atlas settings.
    Assert: the file holds each value.
    """
    call_tool("update_settings", changes)

    settings = load_user_settings(data_dir / "settings.yaml", ToolGroup)

    assert {name: getattr(settings, name) for name in changes} == changes


@pytest.mark.parametrize(
    ("group", "expected"),
    [
        pytest.param(
            ToolGroup.atlas,
            {"atlas_database", "atlas_range_max", "atlas_lease_seconds", "atlas_trigram_threshold", "remove"},
            id="atlas",
        ),
        pytest.param(
            ToolGroup.vexicon, {"lessons_space", "embedding_repo_id", "device", "vexicon", "remove"}, id="vexicon"
        ),
    ],
)
@pytest.mark.parametrize("tool", ["update_settings"])
def test_update_settings_takes_only_the_settings_of_the_groups_served(
    data_dir: Path, group: ToolGroup, expected: set[str], tool: str
) -> None:
    """
    Arrange: a server that serves one tool group.
    Act: list its tools.
    Assert: update_settings takes the settings of that group, the keys to remove, and no other.
    """

    async def call() -> set[str]:
        settings = ServerSettings(data_dir=data_dir, tool_groups=frozenset({group}))
        async with Client(build_server(settings)) as client:
            [found] = [each for each in await client.list_tools() if each.name == tool]
            return set(found.input_schema["properties"])

    assert asyncio.run(call()) == expected


@pytest.mark.parametrize(("wrong", "changes"), [("device: [cpu\n", {"lessons_space": "notes"})])
def test_a_repair_keeps_the_file_that_is_not_yaml(tmp_path: Path, wrong: str, changes: dict[str, object]) -> None:
    """
    Arrange: a settings file that is not valid YAML.
    Act: save a setting.
    Assert: the old text is kept in another file, and the settings file holds the saved setting.
    """
    path = tmp_path / "settings.yaml"
    path.write_text(wrong)

    kept = save_user_settings(path, changes, (), ToolGroup)

    assert kept is not None
    assert kept.read_text() == wrong
    assert load_user_settings(path, ToolGroup) == UserSettings.model_validate(changes)


@pytest.mark.parametrize("wrong", ["device: [cpu\n"])
@pytest.mark.parametrize(
    ("changes", "remove", "error"), [({"device": "tpu"}, [], BadSettings), ({"device": "cpu"}, ["devise"], BadRemoval)]
)
def test_a_refused_repair_leaves_the_broken_file_where_it_was(
    tmp_path: Path, wrong: str, changes: dict[str, object], remove: list[str], error: type[ValueError]
) -> None:
    """
    Arrange: a settings file that is not valid YAML.
    Act: save a wrong value, or remove a key that is not in the file.
    Assert: the save is refused, and the folder has the same one file with the same text.
    """
    path = tmp_path / "settings.yaml"
    path.write_text(wrong)

    with pytest.raises(error):
        save_user_settings(path, changes, remove, ToolGroup)

    assert {each: each.read_text() for each in tmp_path.iterdir()} == {path: wrong}


async def call_server(settings: ServerSettings, name: str, arguments: dict[str, object]) -> tuple[bool, str]:
    async with Client(build_server(settings)) as client:
        result = await client.call_tool(name, arguments, raise_on_error=False)
        return result.is_error, join_text(result.content)


def choose_default_folder(folder: Path, monkeypatch: pytest.MonkeyPatch) -> ServerSettings:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(folder))
    return ServerSettings(tool_groups=frozenset({ToolGroup.atlas, ToolGroup.handoffs}))


def choose_named_folder(folder: Path, monkeypatch: pytest.MonkeyPatch) -> ServerSettings:
    return ServerSettings(
        data_dir=folder / "agent-skills", tool_groups=frozenset({ToolGroup.atlas, ToolGroup.handoffs})
    )


def fill_location(arguments: dict[str, object], location: Path) -> dict[str, object]:
    return {key: str(location) if value == "{repo}" else value for key, value in arguments.items()}


@pytest.mark.parametrize("choose", [choose_default_folder, choose_named_folder])
@pytest.mark.parametrize(
    ("group", "made"),
    [
        pytest.param(ToolGroup.handoffs, set[str](), id="handoffs"),
        pytest.param(
            ToolGroup.atlas, {"data", "data/agent-skills", "data/agent-skills/data-atlas.sqlite3"}, id="atlas"
        ),
    ],
)
def test_start_up_makes_only_the_first_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    choose: Callable[[Path, pytest.MonkeyPatch], ServerSettings],
    group: ToolGroup,
    made: set[str],
) -> None:
    """
    Arrange: a data folder that is not there, the default one or a chosen one, and one tool group.
    Act: start the server and call get_settings.
    Assert: the report names the data folder. The atlas group made its database there and the other group made nothing.
    """
    settings = choose(tmp_path / "data", monkeypatch).model_copy(update={"tool_groups": frozenset({group})})

    failed, said = asyncio.run(call_server(settings, "get_settings", {}))

    assert not failed
    assert f"data_dir: {tmp_path / 'data' / 'agent-skills'}" in said.splitlines()
    assert {each.relative_to(tmp_path).as_posix() for each in tmp_path.rglob("*")} == made


@pytest.mark.parametrize("choose", [choose_default_folder, choose_named_folder])
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("update_settings", {"atlas_range_max": 100}),
        ("save_handoff", {"project_dir": "/work/shop", "slug": "first", "content": "note"}),
        ("list_handoffs", {"project_dir": "/work/shop"}),
        ("atlas_list_inventory", {"location": "{repo}"}),
    ],
)
def test_first_call_works_without_a_data_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    choose: Callable[[Path, pytest.MonkeyPatch], ServerSettings],
    tool: str,
    arguments: dict[str, object],
) -> None:
    """
    Arrange: a folder with one file, and a data folder that is not there.
    Act: call a tool.
    Assert: the call works, and the data folder is there.
    """
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "a.txt").write_text("text\n")
    settings = choose(tmp_path / "data", monkeypatch)

    failed, said = asyncio.run(call_server(settings, tool, fill_location(arguments, tmp_path / "repo")))

    assert not failed, said
    assert settings.data_dir.is_dir()


@pytest.mark.parametrize("name", ["data"])
def test_get_settings_names_a_data_folder_that_cannot_be_made(tmp_path: Path, name: str) -> None:
    """
    Arrange: a file where the parent of the data folder has to be, and a server for handoffs.
    Act: build the server and call get_settings.
    Assert: the server starts, and the report names the data folder.
    """
    (tmp_path / name).write_text(name)
    settings = ServerSettings(data_dir=tmp_path / name / "agent-skills", tool_groups=frozenset({ToolGroup.handoffs}))

    failed, said = asyncio.run(call_server(settings, "get_settings", {}))

    assert not failed
    assert f"data_dir: {settings.data_dir}" in said.splitlines()


@pytest.mark.parametrize("name", ["data"])
@pytest.mark.parametrize(
    ("tool", "arguments"), [("save_handoff", {"project_dir": "/work/shop", "slug": "first", "content": "note"})]
)
def test_a_write_says_that_the_data_folder_cannot_be_made(
    tmp_path: Path, name: str, tool: str, arguments: dict[str, object]
) -> None:
    """
    Arrange: a file where the parent of the data folder has to be, and a server for handoffs.
    Act: call a tool that writes.
    Assert: the call fails and names that file.
    """
    (tmp_path / name).write_text(name)
    settings = ServerSettings(data_dir=tmp_path / name / "agent-skills", tool_groups=frozenset({ToolGroup.handoffs}))

    failed, said = asyncio.run(call_server(settings, tool, arguments))

    assert failed
    assert str(tmp_path / name) in said


@pytest.mark.parametrize("name", ["data"])
def test_a_data_folder_that_cannot_be_made_stops_the_start_of_data_atlas(tmp_path: Path, name: str) -> None:
    """
    Arrange: a file where the parent of the data folder has to be.
    Act: build the server with Data Atlas.
    Assert: it raises the error of the system.
    """
    (tmp_path / name).write_text(name)
    settings = ServerSettings(data_dir=tmp_path / name / "agent-skills", tool_groups=frozenset({ToolGroup.atlas}))

    with pytest.raises(NotADirectoryError):
        build_server(settings)


@pytest.mark.parametrize(
    ("wrong", "changes", "taken", "expected"),
    [
        pytest.param("device: [cpu\n", {"device": "cpu"}, {}, "settings.yaml.broken", id="first"),
        pytest.param(
            "device: [cpu\n",
            {"device": "cpu"},
            {"settings.yaml.broken": "older\n", "settings.yaml.broken1": "old\n"},
            "settings.yaml.broken2",
            id="two-names-taken",
        ),
    ],
)
def test_a_repair_takes_the_first_free_name(
    tmp_path: Path, wrong: str, changes: dict[str, object], taken: dict[str, str], expected: str
) -> None:
    """
    Arrange: a settings file that is not valid YAML, and files that earlier repairs kept.
    Act: save a setting.
    Assert: the old text is under the first free name, and the files of earlier repairs hold the same text as before.
    """
    path = tmp_path / "settings.yaml"
    path.write_text(wrong)
    for name, text in taken.items():
        (tmp_path / name).write_text(text)

    kept = save_user_settings(path, changes, (), ToolGroup)

    assert kept == tmp_path / expected
    assert (tmp_path / expected).read_text() == wrong
    assert {name: (tmp_path / name).read_text() for name in taken} == taken


@pytest.mark.parametrize(("text", "expected"), [("atlas_database: null\n", UserSettings())])
def test_a_null_atlas_database_means_the_default(tmp_path: Path, text: str, expected: UserSettings) -> None:
    """
    Arrange: a settings file whose atlas_database is null.
    Act: load the settings.
    Assert: they are the defaults.
    """
    path = tmp_path / "settings.yaml"
    path.write_text(text)

    assert load_user_settings(path, ToolGroup) == expected


@pytest.mark.parametrize("name", ["atlas_range_max", "atlas_lease_seconds", "atlas_trigram_threshold"])
@pytest.mark.parametrize("text", ["{name}: null\n"])
def test_a_null_atlas_number_is_refused(tmp_path: Path, name: str, text: str) -> None:
    """
    Arrange: a settings file with null for a Data Atlas number.
    Act: load the settings.
    Assert: validation fails and names the key.
    """
    path = tmp_path / "settings.yaml"
    path.write_text(text.format(name=name))

    with pytest.raises(BadSettings, match=name):
        load_user_settings(path, ToolGroup)


@pytest.mark.parametrize(
    ("wrong", "group"),
    [("device: tpu\n", ToolGroup.atlas), ("atlas_range_max: 0\n", ToolGroup.vexicon)],
)
def test_a_wrong_setting_of_another_group_is_not_read(tmp_path: Path, wrong: str, group: ToolGroup) -> None:
    """
    Arrange: a settings file with a wrong value for a tool group that the server does not serve.
    Act: load the settings of the group that it serves.
    Assert: they load, with the defaults.
    """
    path = tmp_path / "settings.yaml"
    path.write_text(wrong)

    assert load_user_settings(path, {group}) == UserSettings()


@pytest.mark.parametrize(("wrong", "tool", "said"), [("device: tpu\n", "vexicon_probe", 'device is "tpu"')])
def test_a_wrong_setting_keeps_the_vexicon_tools_listed(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, wrong: str, tool: str, said: str
) -> None:
    """
    Arrange: a settings file with a wrong device, and an installed vexicon that has one tool.
    Act: list the tools and call the vexicon tool.
    Assert: it is listed, and the call is an error that names the setting.
    """
    (data_dir / "settings.yaml").write_text(wrong)
    probe = FastMCP("vexicon")

    @probe.tool(name="probe")
    def answer_probe() -> str:
        return "ran"

    def report_installed(command: VexiconCommand, seconds: float) -> Outcome:
        return Ended(command.requirement, 0)

    def create_local_proxy(target: object, *, name: str, middleware: list[Middleware]) -> FastMCPProxy:
        return create_proxy(probe, name=name, middleware=middleware)

    monkeypatch.setattr(mount, "check_vexicon_install", report_installed)
    monkeypatch.setattr(proxy, "create_proxy", create_local_proxy)
    settings = ServerSettings(
        data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0", tool_groups=frozenset({ToolGroup.vexicon})
    )

    async def call() -> tuple[list[str], bool, str]:
        async with Client(build_server(settings)) as client:
            names = [each.name for each in await client.list_tools()]
            result = await client.call_tool(tool, {}, raise_on_error=False)
            return names, result.is_error, join_text(result.content)

    names, failed, text = asyncio.run(call())

    assert tool in names
    assert failed
    assert said in text


@pytest.mark.parametrize("group", [ToolGroup.vexicon])
@pytest.mark.parametrize("tool", ["update_settings"])
@pytest.mark.parametrize(
    ("text", "arguments", "said", "after"),
    [
        pytest.param(
            "device: cpu\natlas_range_max: 5\n",
            {"remove": ["device"]},
            "device is a setting",
            "device: cpu\natlas_range_max: 5\n",
            id="known-key",
        ),
        pytest.param(
            "device: cpu\nold: 1\n",
            {"remove": ["old", "atlas_range_max"]},
            "atlas_range_max is a setting",
            "device: cpu\nold: 1\n",
            id="unknown-and-known-key",
        ),
        pytest.param(
            "device: cpu\n", {"remove": ["old"]}, "- old is not in the file.", "device: cpu\n", id="absent-key"
        ),
        pytest.param(
            "device: cpu\nold: 1\n", {"remove": ["old"]}, "Removed old from", "device: cpu\n", id="unknown-key"
        ),
    ],
)
def test_remove_deletes_only_keys_that_are_not_settings(
    data_dir: Path, group: ToolGroup, tool: str, text: str, arguments: dict[str, object], said: str, after: str
) -> None:
    """
    Arrange: a server of one tool group, and a settings file with settings of either group and unknown keys.
    Act: call update_settings to remove keys.
    Assert: a call that names a setting or an absent key is refused and leaves the file as it was. An unknown key goes.
    """
    path = data_dir / "settings.yaml"
    path.write_text(text)
    settings = ServerSettings(data_dir=data_dir, tool_groups=frozenset({group}))

    async def call() -> str:
        async with Client(build_server(settings)) as client:
            result = await client.call_tool(tool, arguments, raise_on_error=False)
            return join_text(result.content)

    reply = asyncio.run(call())

    assert said in reply
    assert path.read_text() == after


@pytest.mark.parametrize(
    ("group", "tool", "arguments", "expected"),
    [
        pytest.param(
            ToolGroup.atlas,
            "update_settings",
            {"atlas_range_max": 0, "atlas_trigram_threshold": 7},
            [
                "- atlas_range_max is 0. Input should be greater than 0. Use an integer above 0.",
                "- atlas_trigram_threshold is 7. Input should be less than or equal to 1. Use a number "
                "above 0 and at most 1.",
            ],
            id="two-values",
        ),
        pytest.param(
            ToolGroup.vexicon,
            "update_settings",
            {"device": "tpu"},
            ['- device is "tpu". Input should be \'auto\', \'cpu\' or \'cuda\'. Use one of "auto", "cpu", "cuda".'],
            id="choice",
        ),
        pytest.param(
            ToolGroup.vexicon,
            "update_settings",
            {"atlas_range_max": 5},
            [
                "- atlas_range_max is 5. This field is not accepted here. Use only remove, lessons_space, "
                "embedding_repo_id, device, vexicon."
            ],
            id="setting-of-another-group",
        ),
        pytest.param(
            ToolGroup.vexicon,
            "get_settings",
            {"name": "x"},
            ['- name is "x". This field is not accepted here. Use no fields.'],
            id="no-arguments",
        ),
        pytest.param(
            ToolGroup.handoffs,
            "list_handoffs",
            {},
            ["- project_dir is missing. Use a string."],
            id="missing",
        ),
        pytest.param(
            ToolGroup.handoffs,
            "list_handoffs",
            {"project_dir": "/"},
            ['- project_dir is "/". It must be a path that ends in a directory name. Use a string.'],
            id="path-without-a-name",
        ),
        pytest.param(
            ToolGroup.handoffs,
            "save_handoff",
            {"project_dir": "/repo", "slug": "!!", "content": 3},
            [
                '- slug is "!!". It must have at least one letter or digit. Use a string.',
                "- content is 3. Input should be a valid string. Use a string.",
            ],
            id="save-handoff",
        ),
        pytest.param(
            ToolGroup.handoffs,
            "save_handoff",
            {"project_dir": "/repo", "slug": "!" * 500, "content": "x"},
            [f'- slug is "{"!" * 500}". It must have at least one letter or digit. Use a string.'],
            id="long-value-in-full",
        ),
        pytest.param(
            ToolGroup.handoffs,
            "read_handoff",
            {"project_dir": "/repo", "name": "x"},
            ['- name is "x". It must be a handoff name such as 20261201T093000-fix-the-build. Use a string.'],
            id="read-handoff",
        ),
    ],
)
def test_a_bad_argument_is_one_plain_line_for_each_problem(
    data_dir: Path, group: ToolGroup, tool: str, arguments: dict[str, object], expected: list[str]
) -> None:
    """
    Arrange: a server that serves one tool group.
    Act: call one of its tools with arguments that it does not accept.
    Assert: the call is an error with one line for each problem. The line says what was sent, what is wrong and what is
    accepted.
    """
    before = (data_dir / "settings.yaml").read_text()
    settings = ServerSettings(data_dir=data_dir, tool_groups=frozenset({group}))

    async def call() -> tuple[bool, str]:
        async with Client(build_server(settings)) as client:
            result = await client.call_tool(tool, arguments, raise_on_error=False)
            return result.is_error, join_text(result.content)

    failed, text = asyncio.run(call())

    assert failed
    assert text.splitlines()[1:] == expected
    assert (data_dir / "settings.yaml").read_text() == before


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (["--tool-groups=nope"], "argument --tool-groups: 'nope' is not a valid ToolGroup. Choose from"),
        (["--data-dir=/tmp"], "unrecognized arguments: --data-dir=/tmp"),
    ],
)
def test_a_wrong_command_line_is_one_plain_line(arguments: list[str], said: str) -> None:
    """
    Arrange: a tool group that does not exist, or a setting that is not an argument.
    Act: start the server with it.
    Assert: it ends with an error whose last line says what is wrong, and without a traceback.
    """
    done = subprocess.run(
        [sys.executable, "-c", "from agent_skills_mcp.server import run_server; run_server()", *arguments],
        capture_output=True,
        check=False,
        text=True,
    )

    assert done.returncode
    assert said in done.stderr.splitlines()[-1]
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize("group", [ToolGroup.atlas, ToolGroup.vexicon])
def test_update_settings_describes_each_setting_as_the_model_does(data_dir: Path, group: ToolGroup) -> None:
    """
    Arrange: a server of one tool group.
    Act: list its tools.
    Assert: each setting that update_settings takes has the description of the settings model.
    """
    settings = ServerSettings(data_dir=data_dir, tool_groups=frozenset({group}))

    [tool] = build_settings_file_tools(settings)

    found = {name: each["description"] for name, each in tool.parameters["properties"].items() if name != "remove"}
    assert found == {name: UserSettings.model_fields[name].description for name in list_group_settings(group)}
