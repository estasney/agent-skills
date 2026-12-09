from dataclasses import dataclass
from typing import assert_never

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

    def written(part: str | int) -> bool:
        """
        A location part that names an argument, a position or a field as the caller wrote it. The parsing library
        adds other parts: the name of a validator or of a union branch, such as `function-wrap[from_key()]`, `none`
        or the name of a model class.
        """
        match part:
            case int():
                return True
            case str():
                return not ("[" in part or part[:1].isupper() or part in {"none", "str", "int", "float", "bool"})
            case _:
                assert_never(part)

    located = [
        (".".join(str(part) for part in (*under, *problem["loc"]) if written(part)), problem)
        for problem in error.errors()
    ]
    # The `None` branch of an optional value fails whenever its other branch fails, and a list counts only the items
    # that parse. Such a problem says nothing more when the same location, or an item inside a list, holds another.
    located = [
        (location, problem)
        for location, problem in located
        if not any(
            other is not problem
            and (
                (problem["type"] == "none_required" and place == location)
                or (problem["type"] == "too_short" and place.startswith(f"{location}."))
            )
            for place, other in located
        )
    ]
    return tuple(
        dict.fromkeys(f"{location}: {words(problem)}" if location else words(problem) for location, problem in located)
    )
