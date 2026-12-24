from collections.abc import Mapping
from typing import override

from agent_skills_mcp.atlas.errors.base import ArgumentRefused, Refusal
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.problems import Problem, format_value


class UnknownEntity(ArgumentRefused):
    def __init__(self, entity: int) -> None:
        super().__init__(
            "entities",
            f"{Letter.ENTITY.format_id(entity)} is not an entity in the database",
            "ids of entities in the database, such as Q12",
        )


class UnknownTarget(ArgumentRefused):
    def __init__(self, argument: str, entity: int) -> None:
        super().__init__(
            argument,
            f"{Letter.ENTITY.format_id(entity)} is not an entity in the database",
            "the id of an entity such as a result of search_entities",
        )


class FileMerged(ArgumentRefused):
    def __init__(self, entity: int) -> None:
        super().__init__(
            "entities",
            f"{Letter.ENTITY.format_id(entity)} is a file or directory in the inventory and cannot be merged. "
            "A merge says that entities are the same thing. "
            "A link from a thing to the file that defines it is not supported",
            "the id of an entity that is not a file or directory in the inventory",
        )


class SameEntity(ArgumentRefused):
    def __init__(self, entity: int) -> None:
        super().__init__(
            "entities",
            f"Every id in the list leads to {Letter.ENTITY.format_id(entity)}",
            "ids of different entities",
        )


class PathNamed(ArgumentRefused):
    def __init__(self, entity: int) -> None:
        super().__init__(
            "entity",
            f"{Letter.ENTITY.format_id(entity)} is a file or directory in the inventory. Its label is its path. "
            "Its label and description cannot be edited",
            "only new aliases for this entity or the id of another entity",
        )


class NothingToEdit(Refusal):
    def __init__(self) -> None:
        super().__init__("An edit needs a label, a description or aliases")

    @override
    def list_problems(self, arguments: Mapping[str, object]) -> list[Problem]:
        return [
            Problem(
                name="arguments",
                sent=format_value(arguments),
                wrong=self.wrong,
                accepted="at least one of label, description and aliases",
            )
        ]


class TermsTaken(Refusal):
    def __init__(self, entity: int) -> None:
        self.entity = Letter.ENTITY.format_id(entity)
        super().__init__(f"{self.entity} already has this label and description")

    @override
    def list_problems(self, arguments: Mapping[str, object]) -> list[Problem]:
        sent = {name: arguments[name] for name in ("label", "description") if arguments.get(name) is not None}
        return [
            Problem(
                name=" and ".join(sent),
                verb="is" if len(sent) == 1 else "are",
                sent=" and ".join(format_value(value) for value in sent.values()),
                wrong=self.wrong,
                accepted=f"a label or description that tells the entity apart from {self.entity}. "
                f"Or use merge_entities when it is the same thing as {self.entity}",
            )
        ]
