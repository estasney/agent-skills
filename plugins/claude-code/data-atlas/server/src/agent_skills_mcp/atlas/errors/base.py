from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import override

from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.problems import Problem, end_sentence, format_value


class AtlasError(Exception):
    pass


class Refusal(AtlasError, ABC):
    def __init__(self, wrong: str) -> None:
        super().__init__(wrong)
        self.wrong = wrong

    @abstractmethod
    def list_problems(self, arguments: Mapping[str, object]) -> list[Problem]: ...


class ArgumentRefused(Refusal):
    def __init__(self, argument: str, wrong: str, accepted: str) -> None:
        super().__init__(wrong)
        self.argument = argument
        self.accepted = accepted

    @override
    def list_problems(self, arguments: Mapping[str, object]) -> list[Problem]:
        return [
            Problem(
                name=self.argument,
                sent=format_value(arguments[self.argument]),
                wrong=self.wrong,
                accepted=self.accepted,
            )
        ]


class ListRefused(Refusal):
    def __init__(self, refusals: Mapping[int, ArgumentRefused]) -> None:
        super().__init__(" ".join(end_sentence(why.wrong) for _, why in sorted(refusals.items())))
        self.refusals = refusals

    @override
    def list_problems(self, arguments: Mapping[str, object]) -> list[Problem]:
        return [
            Problem(
                name=f"{why.argument}[{index}]",
                sent=format_value(TypeAdapter(list[JsonValue]).validate_python(arguments[why.argument])[index]),
                wrong=why.wrong,
                accepted=why.accepted,
            )
            for index, why in sorted(self.refusals.items())
        ]
