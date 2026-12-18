import asyncio
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import ValidationError

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup, load_user_settings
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

    assert names == ["get_settings", "list_handoffs", "read_handoff", "save_handoff"]


def test_vexicon_that_cannot_start_leaves_other_tools(tmp_path: Path) -> None:
    """
    Arrange: vexicon pinned to a local path that does not exist, so uvx fails without the network.
    Act: list the server's tools.
    Assert: the server's own tools are still listed, and the vexicon data directory exists.
    """
    names = tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.handoffs, ToolGroup.vexicon}))

    assert names == ["get_settings", "list_handoffs", "read_handoff", "save_handoff"]
    assert (tmp_path / "vexicon").is_dir()


def test_tool_groups_select_the_tools(tmp_path: Path) -> None:
    """
    Arrange: vexicon pinned to a local path that does not exist, and only the vexicon group turned on.
    Act: list the server's tools.
    Assert: the handoff tools are absent, get_settings is present, and the vexicon data directory exists.
    """
    names = tool_names(tmp_path, str(tmp_path / "missing"), frozenset({ToolGroup.vexicon}))

    assert names == ["get_settings"]
    assert (tmp_path / "vexicon").is_dir()


def test_handoffs_group_alone_does_not_start_vexicon(tmp_path: Path) -> None:
    """
    Arrange: a data directory with vexicon on in the settings, and only the handoffs group turned on.
    Act: list the server's tools.
    Assert: the handoff tools are listed, and no vexicon data directory is created.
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
    Assert: the record names the absolute database file in use: data-atlas.sqlite3 in the data directory when unset,
    and a relative value under the data directory.
    """
    (data_dir / "settings.yaml").write_text(settings_text.format(data_dir=data_dir))

    report = call_tool("get_settings", {})

    assert expected.format(data_dir=data_dir) in report.splitlines()
