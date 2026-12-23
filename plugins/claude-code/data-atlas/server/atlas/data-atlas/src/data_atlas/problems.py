import json

from pydantic import BaseModel, ConfigDict


class Problem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    sent: str
    wrong: str
    accepted: str

    def format_line(self, verb: str = "sent") -> str:
        return f"- {self.name}: {verb} {self.sent}. Problem: {self.wrong}. Accepted: {self.accepted}."


def format_problem_count(problems: int) -> str:
    match problems:
        case 1:
            return "1 problem"
        case _:
            return f"{problems} problems"


class Problems(Exception):
    def __init__(self, problems: list[Problem]) -> None:
        self.problems = problems
        super().__init__(
            "\n".join(
                [
                    f"Refused; nothing changed. {format_problem_count(len(problems))}, one per line:",
                    *(each.format_line() for each in problems),
                ]
            )
        )


def format_value(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 120 else f"{text[:119]}…"
