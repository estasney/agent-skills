from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings, load_user_settings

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


def test_data_dir_comes_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: AGENT_SKILLS_DATA_DIR set to a temporary directory.
    Act: read the server settings.
    Assert: the data directory and settings file follow the variable.
    """
    monkeypatch.setenv("AGENT_SKILLS_DATA_DIR", str(tmp_path))

    settings = ServerSettings()

    assert (settings.data_dir, settings.settings_file) == (tmp_path, tmp_path / "settings.yaml")


def test_get_settings_tool_reports_file_and_values(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a settings file that names a lessons space.
    Act: call get_settings.
    Assert: the record shows the file path and the value from the file.
    """
    (data_dir / "settings.yaml").write_text("lessons_space: notes\n")

    report = call_tool("get_settings", {})

    assert f"settings_file: {data_dir / 'settings.yaml'}" in report.splitlines()
    assert "  lessons_space: notes" in report.splitlines()
