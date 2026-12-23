from collections.abc import Collection, Mapping
from pathlib import Path

from pydantic import JsonValue, TypeAdapter, ValidationError

from agent_skills_mcp.accepted import describe_fields
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.problems import Problem, format_value
from agent_skills_mcp.schema import compact_schema
from agent_skills_mcp.settings import ToolGroup
from agent_skills_mcp.user_settings.errors import BadSettings
from agent_skills_mcp.user_settings.groups import list_served_settings
from agent_skills_mcp.validation import explain_validation_error


def check_settings(path: Path, found: Mapping[object, object], groups: Collection[ToolGroup]) -> UserSettings:
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(UserSettings.model_json_schema()))
    problems = [
        Problem(
            name=str(key), sent=format_value(value), wrong="This is not a setting", accepted=describe_fields(schema)
        )
        for key, value in found.items()
        if str(key) not in UserSettings.model_fields
    ]
    served = list_served_settings(groups)
    try:
        settings = UserSettings.model_validate({str(key): value for key, value in found.items() if key in served})
    except ValidationError as error:
        problems += [explain_validation_error(each, schema) for each in error.errors()]
        raise BadSettings(path, [each.format_line("holds") for each in problems]) from error
    if problems:
        raise BadSettings(path, [each.format_line("holds") for each in problems])
    return settings
