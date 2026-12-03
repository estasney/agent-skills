"""
The result of a boundary check. Each boundary of the atlas (an extraction, a declaration, a judgment, a catalog
import) parses its input and either accepts it whole or refuses it with every problem at once.
"""

from dataclasses import dataclass

from pydantic import ValidationError

from agent_skills_mcp.atlas.claims import Claim


@dataclass(frozen=True)
class Accepted:
    claims: tuple[Claim, ...]


@dataclass(frozen=True)
class Refused:
    """Nothing from the return entered the atlas. The agent corrects each problem and returns again."""

    problems: tuple[str, ...]


def validation_problems(error: ValidationError) -> tuple[str, ...]:
    """One line per error: where it is, then what is wrong. An error of the whole input has no location."""
    return tuple(
        f"{location}: {problem['msg']}"
        if (location := ".".join(str(part) for part in problem["loc"]))
        else problem["msg"]
        for problem in error.errors()
    )
