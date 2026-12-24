from collections.abc import Collection, Mapping
from pathlib import Path

import yaml

from agent_skills_mcp.settings import ToolGroup
from agent_skills_mcp.user_settings.check import check_settings
from agent_skills_mcp.user_settings.read import read_settings


def save_user_settings(path: Path, changes: Mapping[str, object], groups: Collection[ToolGroup]) -> None:
    merged = {**read_settings(path), **changes}
    check_settings(path, merged, groups)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(merged, sort_keys=False), encoding="utf-8")
