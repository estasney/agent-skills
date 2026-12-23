import json

from pydantic import BaseModel, ConfigDict


def end_sentence(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


class Problem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    sent: str
    wrong: str | None = None
    accepted: str
    verb: str = "is"

    def format_line(self) -> str:
        return " ".join(
            [
                f"- {self.name} {self.verb} {self.sent}.",
                *([end_sentence(self.wrong)] if self.wrong else []),
                end_sentence(f"Use {self.accepted}"),
            ]
        )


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
                    f"The call is refused and nothing changed. It has {format_problem_count(len(problems))}.",
                    *(each.format_line() for each in problems),
                ]
            )
        )


def format_value(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 120 else f"{text[:119]}…"
