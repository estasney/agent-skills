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


def validation_problems(error: ValidationError) -> tuple[str, ...]:
    """One line per error, in words: a missing argument is named as such, and a message carries no type prefix."""

    def words(problem: ErrorDetails) -> str:
        match problem["type"]:
            case "missing" | "missing_argument":
                return "required, and not given"
            case _:
                return problem["msg"].removeprefix("Value error, ")

    return tuple(
        f"{location}: {words(problem)}"
        if (location := ".".join(str(part) for part in problem["loc"]))
        else words(problem)
        for problem in error.errors()
    )
