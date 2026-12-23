from collections.abc import Collection, Mapping
from itertools import chain, count
from pathlib import Path

import yaml

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ToolGroup
from agent_skills_mcp.user_settings.check import check_settings
from agent_skills_mcp.user_settings.errors import BadRemoval, BrokenFile
from agent_skills_mcp.user_settings.read import read_settings


def check_removal(current: Mapping[object, object], remove: Collection[str]) -> None:
    keys = {str(key) for key in current}
    if refused := [
        *(
            f"{key} is a setting. Only keys that are not settings can be removed"
            for key in remove
            if key in UserSettings.model_fields
        ),
        *(f"{key} is not in the file" for key in remove if key not in UserSettings.model_fields and key not in keys),
    ]:
        raise BadRemoval(refused)


def claim_free_name(path: Path) -> Path:
    names = chain([f"{path.name}.broken"], (f"{path.name}.broken{number}" for number in count(1)))
    while True:
        claimed = path.with_name(next(names))
        try:
            claimed.open("x").close()
        except FileExistsError:
            continue
        return claimed


def move_aside(path: Path) -> Path:
    claimed = claim_free_name(path)
    try:
        return path.replace(claimed)
    except OSError:
        claimed.unlink()
        raise


def write_settings(path: Path, settings: Mapping[object, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(dict(settings), sort_keys=False), encoding="utf-8")


def save_user_settings(
    path: Path, changes: Mapping[str, object], remove: Collection[str], groups: Collection[ToolGroup]
) -> Path | None:
    try:
        current = read_settings(path)
        broken = False
    except BrokenFile:
        current = {}
        broken = True
    check_removal(current, remove)
    merged = {**{key: value for key, value in current.items() if str(key) not in remove}, **changes}
    check_settings(path, merged, groups)
    moved = move_aside(path) if broken else None
    write_settings(path, merged)
    return moved
