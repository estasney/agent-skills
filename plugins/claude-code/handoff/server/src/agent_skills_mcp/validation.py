from pydantic import JsonValue
from pydantic_core import ErrorDetails

from .accepted import describe_accepted, describe_fields
from .problems import Problem, format_value
from .schema import drop_tags, find_schema_at


def format_segment(part: int | str) -> str:
    match part:
        case int():
            return f"[{part}]"
        case str():
            return f".{part}"


def format_location(loc: tuple[int | str, ...]) -> str:
    return "".join(format_segment(part) for part in loc).lstrip(".") or "arguments"


def explain_validation_error(error: ErrorDetails, schema: JsonValue) -> Problem:
    loc = tuple(error["loc"])
    match error["type"]:
        case "missing" | "missing_argument" | "missing_keyword_only_argument" | "missing_positional_only_argument":
            sent, accepted = "nothing", describe_accepted(find_schema_at(schema, loc), schema)
        case "extra_forbidden" | "unexpected_keyword_argument" | "unexpected_positional_argument":
            sent, accepted = format_value(error["input"]), describe_fields(find_schema_at(schema, loc[:-1]))
        case _:
            sent, accepted = format_value(error["input"]), describe_accepted(find_schema_at(schema, loc), schema)
    return Problem(
        name=format_location(drop_tags(schema, loc)),
        sent=sent,
        wrong=error["msg"].removeprefix("Value error, "),
        accepted=accepted,
    )
