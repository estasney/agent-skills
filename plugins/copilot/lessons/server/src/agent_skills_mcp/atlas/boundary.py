from dataclasses import dataclass

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from agent_skills_mcp.atlas.claims import Claim


@dataclass(frozen=True)
class Accepted:
    claims: tuple[Claim, ...]
    problems: tuple[str, ...] = ()
    """The problems of the statements that were refused while these claims were accepted."""


@dataclass(frozen=True)
class Refused:
    """Nothing entered the atlas. Fix each problem and resubmit."""

    problems: tuple[str, ...]


def validation_problems(error: ValidationError, under: tuple[str, ...] = ()) -> tuple[str, ...]:
    """
    One line per error: its location, joined with `: ` to its problem in words. A problem that a worker can cause is
    worded here, and no message carries a type prefix. `under`: the location that holds the validated value.
    """

    def words(problem: ErrorDetails) -> str:
        match problem["type"]:
            case "missing" | "missing_argument":
                return "required, and not given"
            case "list_type":
                return "must be a list"
            case "dict_type" | "model_type" | "model_attributes_type":
                return "must be an object"
            case "string_type":
                return "must be a text"
            case "string_too_short":
                return "must be a text that is not empty"
            case "int_type" | "int_parsing" | "int_from_float":
                return "must be a whole number"
            case _:
                return problem["msg"].removeprefix("Value error, ")

    return tuple(
        f"{location}: {words(problem)}"
        if (location := ".".join(str(part) for part in (*under, *problem["loc"])))
        else words(problem)
        for problem in error.errors()
    )
