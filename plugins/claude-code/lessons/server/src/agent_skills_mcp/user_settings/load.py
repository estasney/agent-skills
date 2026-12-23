from collections.abc import Collection
from pathlib import Path

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ToolGroup
from agent_skills_mcp.user_settings.check import check_settings
from agent_skills_mcp.user_settings.read import read_settings


def load_user_settings(path: Path, groups: Collection[ToolGroup]) -> UserSettings:
    """Missing or empty files give the defaults."""
    return check_settings(path, read_settings(path), groups)
