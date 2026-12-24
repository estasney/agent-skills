from pathlib import Path

from agent_skills_mcp.atlas.models.changes import Created
from agent_skills_mcp.problems import Problem, format_value


class Refusal(Exception):
    def __init__(self, argument: str, wrong: str, accepted: str) -> None:
        super().__init__(wrong)
        self.argument = argument
        self.wrong = wrong
        self.accepted = accepted

    def list_problems(self, arguments: dict[str, object]) -> list[Problem]:
        return [
            Problem(
                name=self.argument,
                sent=format_value(arguments[self.argument]),
                wrong=self.wrong,
                accepted=self.accepted,
            )
        ]


class NotSurveyed(Refusal):
    def __init__(self, location: Path) -> None:
        super().__init__("location", f"{location} has not been surveyed", "a location that inventory_list has surveyed")


class PathTaken(Refusal):
    def __init__(self, entity: int, terms: Created) -> None:
        super().__init__(
            "location",
            f"Q{entity} already has the label {format_value(terms.label)} and the description "
            f"{format_value(terms.description)}, which the inventory gives to that path",
            f"this location again after edit_entity gives Q{entity} another label or description. "
            "Or use a location without that path",
        )
