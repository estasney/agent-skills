from dataclasses import dataclass

from pydantic import ValidationError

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
    """One line per error."""
    return tuple(
        f"{location}: {problem['msg']}"
        if (location := ".".join(str(part) for part in problem["loc"]))
        else problem["msg"]
        for problem in error.errors()
    )
