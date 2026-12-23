from pathlib import Path

import yaml

from agent_skills_mcp.user_settings.errors import BrokenFile


def read_settings(path: Path) -> dict[object, object]:
    if not path.is_file():
        return {}
    try:
        found: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as error:
        raise BrokenFile(path, [f"- it is not UTF-8 text: {error.reason} at byte {error.start}"]) from error
    except yaml.MarkedYAMLError as error:
        mark = error.problem_mark or error.context_mark
        where = f"line {mark.line + 1}" if mark else "the file"
        raise BrokenFile(path, [f"- {where} is not valid YAML: {error.problem or error.context}"]) from error
    except yaml.YAMLError as error:
        raise BrokenFile(path, [f"- it is not valid YAML: {error}"]) from error
    match found:
        case None:
            return {}
        case dict():
            return {**found}
        case _:
            raise BrokenFile(path, ["- it must hold one `key: value` line for each setting"])
