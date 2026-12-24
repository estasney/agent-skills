from collections.abc import Callable

from fastmcp.exceptions import ValidationError as BadCall
from pydantic import JsonValue, TypeAdapter, ValidationError
from pydantic_core import ErrorDetails

from agent_skills_mcp.accepted import describe_accepted
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.git import GitMissing, GitRefused
from agent_skills_mcp.atlas.inventory.listing import ClosedRules, DatabaseLocation, NoLocation
from agent_skills_mcp.atlas.opening import NoDatabase, UnknownRevision
from agent_skills_mcp.atlas.ownership import ForeignDatabase
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, DatabaseSettings, RuntimeSettings, get_setting_name
from agent_skills_mcp.atlas.tools import read_first_sentence
from agent_skills_mcp.atlas.wording import describe_error
from agent_skills_mcp.models.base import UnknownHome
from agent_skills_mcp.problems import Problem, Problems, format_value
from agent_skills_mcp.schema import compact_schema, find_schema_at
from agent_skills_mcp.validation import explain_validation_error


def describe_problem(kind: type[RuntimeSettings], error: ErrorDetails, name_setting: Callable[[str], str]) -> Problem:
    problem = explain_validation_error(
        error, compact_schema(TypeAdapter(JsonValue).validate_python(kind.model_json_schema()))
    )
    name = name_setting(problem.name)
    changes = {
        "name": name,
        "accepted": kind.model_fields[problem.name].description or problem.accepted,
    }
    return problem.model_copy(update=changes)


def explain_settings(error: BadRuntimeSettings, name_setting: Callable[[str], str]) -> list[Problem]:
    return [describe_problem(error.kind, each, name_setting) for each in error.errors]


def read_accepted(loc: tuple[int | str, ...], schema: JsonValue) -> str:
    match find_schema_at(schema, loc):
        case {"description": str(text)}:
            return read_first_sentence(text)
        case other:
            return describe_accepted(other, schema)


def build_refusal(name: str, arguments: dict[str, object], wrong: Exception, accepted: str) -> Problem:
    return Problem(
        name=name,
        sent=format_value(arguments.get(name)) if name in arguments else "missing",
        wrong=describe_error(wrong),
        accepted=accepted,
    )


def explain_error(error: Exception, arguments: dict[str, object], schema: JsonValue) -> Problem | None:
    match error:
        case ForeignDatabase(path=path):
            return Problem(
                name=get_setting_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted=read_accepted(
                    ("database",), TypeAdapter(JsonValue).validate_python(DatabaseSettings.model_json_schema())
                ),
            )
        case UnknownRevision(path=path):
            return Problem(
                name=get_setting_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted="a database that this version made, or this one with the version of Data Atlas that wrote it",
            )
        case NoDatabase(path=path):
            return Problem(
                name=get_setting_name("database"),
                sent=format_value(str(path)),
                wrong=describe_error(error),
                accepted=read_accepted(
                    ("database",), TypeAdapter(JsonValue).validate_python(DatabaseSettings.model_json_schema())
                ),
            )
        case NoLocation() | UnknownHome():
            return build_refusal("location", arguments, error, read_accepted(("location",), schema))
        case DatabaseLocation():
            return build_refusal("location", arguments, error, "a folder or file other than the database")
        case ClosedRules():
            return build_refusal("location", arguments, error, "it again after this server can open them")
        case GitRefused() | GitMissing():
            return build_refusal("location", arguments, error, "a folder that git can read")
        case _:
            return None


def list_problems(error: Exception, arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match error:
        case BadCall(__cause__=ValidationError() as cause):
            return [explain_validation_error(each, schema) for each in cause.errors()]
        case Refusal():
            return error.list_problems(arguments)
        case Problems(problems=found):
            return found
        case BadRuntimeSettings():
            return explain_settings(error, get_setting_name)
        case _:
            return [found] if (found := explain_error(error, arguments, schema)) else []
