from collections.abc import Mapping, Sequence
from typing import override

from agent_skills_mcp.atlas.errors.base import Refusal
from agent_skills_mcp.problems import Problem


class BadRuntimeSettings(Refusal):
    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__("\n".join(each.format_line() for each in problems))
        self.problems = problems

    @override
    def list_problems(self, arguments: Mapping[str, object]) -> list[Problem]:
        return list(self.problems)
