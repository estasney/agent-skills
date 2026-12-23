from pathlib import Path

import yaml

from agent_skills_mcp.models.base import Model
from agent_skills_mcp.user_settings.errors import BrokenFile


class CurrentSettings(Model):
    values: dict[object, object]
    broken: bool


def read_settings(path: Path) -> dict[object, object]:
    if not path.is_file():
        return {}
    try:
        found: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as error:
        raise BrokenFile(path, [f"- It is not UTF-8 text because of {error.reason} at byte {error.start}."]) from error
    except yaml.MarkedYAMLError as error:
        mark = error.problem_mark or error.context_mark
        where = f"Line {mark.line + 1}" if mark else "The file"
        raise BrokenFile(
            path, [f"- {where} is not valid YAML. The parser says {error.problem or error.context}."]
        ) from error
    except yaml.YAMLError as error:
        raise BrokenFile(path, [f"- The file is not valid YAML. The parser says {error}."]) from error
    match found:
        case None:
            return {}
        case dict():
            return {**found}
        case _:
            raise BrokenFile(path, ["- It must have one `key: value` line for each setting."])


def read_repairable(path: Path) -> CurrentSettings:
    try:
        return CurrentSettings(values=read_settings(path), broken=False)
    except BrokenFile:
        return CurrentSettings(values={}, broken=True)
