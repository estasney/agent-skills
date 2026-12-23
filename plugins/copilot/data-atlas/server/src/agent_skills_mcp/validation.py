from pydantic import JsonValue
from pydantic_core import ErrorDetails

from agent_skills_mcp.accepted import describe_accepted, describe_fields
from agent_skills_mcp.problems import Problem, format_value
from agent_skills_mcp.schema import drop_tags, find_schema_at


def format_segment(part: int | str) -> str:
    match part:
        case int():
            return f"[{part}]"
        case str():
            return f".{part}"


def format_location(loc: tuple[int | str, ...]) -> str:
    return "".join(format_segment(part) for part in loc).lstrip(".") or "arguments"


def describe_unknown_field() -> str:
    return "This field is not accepted here"


def explain_validation_error(error: ErrorDetails, schema: JsonValue) -> Problem:
    loc = tuple(error["loc"])
    name = format_location(drop_tags(schema, loc))
    match error["type"]:
        case "missing" | "missing_argument" | "missing_keyword_only_argument" | "missing_positional_only_argument":
            return Problem(name=name, sent="missing", accepted=describe_accepted(find_schema_at(schema, loc), schema))
        case "extra_forbidden" | "unexpected_keyword_argument" | "unexpected_positional_argument":
            return Problem(
                name=name,
                sent=format_value(error["input"]),
                wrong=describe_unknown_field(),
                accepted=describe_fields(find_schema_at(schema, loc[:-1])),
            )
        case _:
            return Problem(
                name=name,
                sent=format_value(error["input"]),
                wrong=error["msg"].removeprefix("Value error, "),
                accepted=describe_accepted(find_schema_at(schema, loc), schema),
            )
