from pathlib import Path

import yaml

from agent_skills_mcp.user_settings.errors import BadSettings


def read_settings(path: Path) -> dict[object, object]:
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as file:
        found: object = yaml.safe_load(file)
    match found:
        case None:
            return {}
        case dict():
            return {**found}
        case _:
            raise BadSettings(path, ["- It must have one `key: value` line for each setting."])
