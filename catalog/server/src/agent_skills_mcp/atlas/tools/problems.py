from collections.abc import Sequence

from pydantic import JsonValue
from pydantic_core import ErrorDetails

from agent_skills_mcp.atlas.tools.schema import (
    describe_accepted,
    describe_fields,
    drop_tags,
    find_schema_at,
    format_value,
)


def format_problem(name: str, sent: str, wrong: str | None, accepted: str) -> str:
    return " ".join([f"- {name} is {sent}.", *([f"{wrong}."] if wrong else []), f"Use {accepted}."])


def format_refusal(problems: Sequence[str]) -> str:
    count = "1 problem" if len(problems) == 1 else f"{len(problems)} problems"
    return "\n".join([f"The call is refused and nothing changed. It has {count}.", *problems])


def format_location(loc: tuple[int | str, ...]) -> str:
    return "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in loc).lstrip(".") or "arguments"


def explain_validation_error(error: ErrorDetails, schema: JsonValue) -> str:
    loc = tuple(error["loc"])
    name = format_location(drop_tags(schema, loc))
    match error["type"]:
        case "missing" | "missing_argument" | "missing_keyword_only_argument" | "missing_positional_only_argument":
            return format_problem(name, "missing", None, describe_accepted(find_schema_at(schema, loc), schema))
        case "extra_forbidden" | "unexpected_keyword_argument" | "unexpected_positional_argument":
            return format_problem(
                name,
                format_value(error["input"]),
                "This field is not accepted here",
                describe_fields(find_schema_at(schema, loc[:-1])),
            )
        case _:
            return format_problem(
                name,
                format_value(error["input"]),
                error["msg"].removeprefix("Value error, "),
                describe_accepted(find_schema_at(schema, loc), schema),
            )
