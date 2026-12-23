from pydantic import JsonValue
from pydantic_core import ErrorDetails

from .accepted import described, field_names
from .problems import Problem, shown
from .schema import untagged, walked


def segment(part: int | str) -> str:
    match part:
        case int():
            return f"[{part}]"
        case str():
            return f".{part}"


def located(loc: tuple[int | str, ...]) -> str:
    return "".join(segment(part) for part in loc).lstrip(".") or "arguments"


def invalid(error: ErrorDetails, schema: JsonValue) -> Problem:
    loc = tuple(error["loc"])
    match error["type"]:
        case "missing" | "missing_argument" | "missing_keyword_only_argument" | "missing_positional_only_argument":
            sent, accepted = "nothing", described(walked(schema, loc), schema)
        case "extra_forbidden" | "unexpected_keyword_argument" | "unexpected_positional_argument":
            sent, accepted = shown(error["input"]), field_names(walked(schema, loc[:-1]))
        case _:
            sent, accepted = shown(error["input"]), described(walked(schema, loc), schema)
    return Problem(
        name=located(untagged(schema, loc)),
        sent=sent,
        wrong=error["msg"].removeprefix("Value error, "),
        accepted=accepted,
    )
