import asyncio
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import ValidationError

from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import Settings, load_settings


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    """
    Arrange: a data directory with no settings file.
    Act: load the settings.
    Assert: every value is the default.
    """
    settings = load_settings(tmp_path / "settings.yaml")

    assert settings == Settings()


def test_file_overrides_only_the_keys_it_names(tmp_path: Path) -> None:
    """
    Arrange: a settings file that sets the device only.
    Act: load the settings.
    Assert: the device changes and the other values keep their defaults.
    """
    path = tmp_path / "settings.yaml"
    path.write_text("device: cuda\n")

    settings = load_settings(path)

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
        load_settings(path)


def test_get_settings_tool_reports_file_and_values(tmp_path: Path) -> None:
    """
    Arrange: the MCP server over an in-memory client, with a settings file that names a lessons space.
    Act: call get_settings.
    Assert: it returns the file path and the value from the file.
    """
    (tmp_path / "settings.yaml").write_text("lessons_space: notes\n")

    async def call() -> dict:
        async with Client(build_server(tmp_path)) as client:
            return (await client.call_tool("get_settings", {})).structured_content

    report = asyncio.run(call())

    assert report["settings_file"] == str(tmp_path / "settings.yaml")
    assert report["settings"]["lessons_space"] == "notes"
