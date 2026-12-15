import asyncio
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from mcp.types import TextContent
from pydantic import ValidationError

from agent_skills_mcp.instructions import build_instructions
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup, load_user_settings, save_user_settings
from agent_skills_mcp.vexicon import build_vexicon_command, vexicon_paths

type ToolCaller = Callable[[str, Mapping[str, object]], str]


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    """
    Arrange: a data directory with no settings file.
    Act: load the settings.
    Assert: every value is the default.
    """
    settings = load_user_settings(tmp_path / "settings.yaml")

    assert settings == UserSettings()


def test_file_overrides_only_the_keys_it_names(tmp_path: Path) -> None:
    """
    Arrange: a settings file that sets the device only.
    Act: load the settings.
    Assert: the device changes and the other values keep their defaults.
    """
    path = tmp_path / "settings.yaml"
    path.write_text("device: cuda\n")

    settings = load_user_settings(path)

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

    with pytest.raises(ValidationError):
        load_user_settings(path)


def test_settings_come_from_pyproject_and_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: the server's directory as the working directory, as the MCP config starts it, and AGENT_SKILLS_DATA_DIR set.
    Act: read the server settings.
    Assert: the vexicon pin comes from `[tool.agent-skills-mcp]`, and the data directory follows the variable.
    """
    monkeypatch.chdir(Path(__file__).resolve().parents[1] / "catalog" / "server")
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(tmp_path))

    settings = ServerSettings()

    assert settings.vexicon_requirement is not None
    assert settings.vexicon_requirement.startswith("vexicon[mcp]==")
    assert (settings.data_dir, settings.settings_file) == (tmp_path, tmp_path / "settings.yaml")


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

    settings = load_user_settings(data_dir / "settings.yaml")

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

    with pytest.raises(ValidationError):
        save_user_settings(path, {"lessons_space": "notes"})

    assert path.read_text() == "devise: cpu\n"


def test_harness_settings_replace_the_file(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: a settings file with one lessons space, and the harness passing another in the environment.
    Act: list the tools and call get_settings.
    Assert: the report shows the harness's space and no settings file, and update_settings is not served.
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

    settings = ServerSettings(data_dir=tmp_path).current_user_settings()

    assert (settings.lessons_space, settings.device) == ("notes", "auto")


def tool_names(data_dir: Path, vexicon_requirement: str, tool_groups: frozenset[ToolGroup]) -> list[str]:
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
    names = tool_names(data_dir, "vexicon[mcp]==0.0.0", frozenset({ToolGroup.handoffs, ToolGroup.vexicon}))

    assert names == ["get_settings", "list_handoffs", "read_handoff", "save_handoff", "update_settings"]


def test_vexicon_that_cannot_start_leaves_other_tools(tmp_path: Path) -> None:
    """
    Arrange: vexicon pinned to a local path that does not exist, so uvx fails without the network.
    Act: list the server's tools.
    Assert: the server's own tools are still listed, and the vexicon data directory exists.
    """
    names = tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.handoffs, ToolGroup.vexicon}))

    assert names == ["get_settings", "list_handoffs", "read_handoff", "save_handoff", "update_settings"]
    assert (tmp_path / "vexicon").is_dir()


def test_tool_groups_select_the_tools(tmp_path: Path) -> None:
    """
    Arrange: vexicon pinned to a local path that does not exist, and only the vexicon group turned on.
    Act: list the server's tools.
    Assert: the handoff tools are absent, get_settings is present, and the vexicon data directory exists.
    """
    names = tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.vexicon}))

    assert names == ["get_settings", "update_settings"]
    assert (tmp_path / "vexicon").is_dir()


def test_handoffs_group_alone_does_not_start_vexicon(tmp_path: Path) -> None:
    """
    Arrange: a data directory with vexicon on in the settings, and only the handoffs group turned on.
    Act: list the server's tools.
    Assert: the handoff tools are listed without update_settings, and no vexicon data directory is created.
    """
    names = tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.handoffs}))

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
def test_vexicon_command_makes_the_hugging_face_cache_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variables: dict[str, str], expected: tuple[str, ...]
) -> None:
    """
    Arrange: a temporary home and the Hugging Face variables of one rule, each a folder below the temporary path.
    Act: build the vexicon command.
    Assert: the hub cache folder of that rule exists, and the other candidates do not.
    """
    for name in ("HF_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name, folder in variables.items():
        monkeypatch.setenv(name, str(tmp_path / folder))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    settings = ServerSettings(data_dir=tmp_path / "data", vexicon_requirement="vexicon[mcp]==0.0.0")

    build_vexicon_command("vexicon[mcp]==0.0.0", vexicon_paths(settings), UserSettings())

    made = sorted(path.relative_to(tmp_path).parts for path in tmp_path.rglob("hub*") if path.is_dir())
    assert made == [expected]


def server_instructions(settings: ServerSettings) -> str:
    return build_server(settings).instructions or ""


def test_instructions_cover_only_served_groups(data_dir: Path) -> None:
    """
    Arrange: a server with only the handoffs group.
    Act: read the server instructions.
    Assert: they describe handoffs and say nothing of settings changes or vexicon.
    """
    instructions = server_instructions(ServerSettings(data_dir=data_dir, tool_groups=frozenset({ToolGroup.handoffs})))

    assert "`list_handoffs`" in instructions
    assert "update_settings" not in instructions
    assert "vexicon_" not in instructions


def test_instructions_name_update_settings_without_harness_settings(data_dir: Path) -> None:
    """
    Arrange: a vexicon server whose settings come from settings.yaml.
    Act: read the server instructions.
    Assert: they name update_settings.
    """
    instructions = server_instructions(ServerSettings(data_dir=data_dir, tool_groups=frozenset({ToolGroup.vexicon})))

    assert "`update_settings`" in instructions


def test_instructions_point_to_harness_settings(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: a vexicon server whose harness passes the settings.
    Act: read the server instructions.
    Assert: they point to the harness's plugin configuration, not update_settings.
    """
    monkeypatch.setenv("AGENT_SKILLS_USER_SETTINGS__VEXICON", "false")

    instructions = server_instructions(ServerSettings(data_dir=data_dir, tool_groups=frozenset({ToolGroup.vexicon})))

    assert "plugin configuration" in instructions
    assert "update_settings" not in instructions


def test_instructions_describe_lessons_when_vexicon_is_mounted() -> None:
    """
    Arrange: the vexicon group on and vexicon mounted.
    Act: build the instructions.
    Assert: they name the lessons space, and the whole text fits Claude Code's 2,048-character limit.
    """
    instructions = build_instructions(frozenset(ToolGroup), vexicon_mounted=True, settings_from_harness=False)

    assert "`lessons_space`" in instructions
    assert len(instructions) <= 2048
