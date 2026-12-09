import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import assert_never

from pydantic import BaseModel, ValidationError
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
    One line per problem text: each location that has the problem, joined with `: ` to the problem in words. The
    lines keep the order of the first location of each problem, and consecutive positions of one list form a range
    (`ranged`). A problem that a worker can cause is worded here, and no message carries a type prefix. `under`: the
    location that holds the validated value.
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

    def record_classes(model: type[BaseModel]) -> Iterator[str]:
        """The name of each record class of this code base below `model`."""
        for below in model.__subclasses__():
            if below.__module__.split(".")[0] == __name__.split(".")[0]:
                yield below.__name__
            yield from record_classes(below)

    library_names = {"none", "str", "int", "float", "bool", *record_classes(BaseModel)}

    def written(part: str | int) -> bool:
        """
        A location part that names an argument, a position, a field or a mapping key as the caller wrote it. The
        parsing library adds other parts: a label such as `function-wrap[from_key()]` or `list[str]`, a scalar type
        name such as `none`, or the name of a record class for a union branch.
        """
        match part:
            case int():
                return True
            case str():
                return part not in library_names and re.fullmatch(r"[a-z]+(-[a-z]+)*\[.*\]", part) is None
            case _:
                assert_never(part)

    located = [
        (tuple(part for part in (*under, *problem["loc"]) if written(part)), problem) for problem in error.errors()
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
                or (
                    problem["type"] == "too_short" and len(place) > len(location) and place[: len(location)] == location
                )
            )
            for place, other in located
        )
    ]
    grouped: dict[tuple[bool, str], list[Location]] = {}
    for location, problem in located:
        held = grouped.setdefault((bool(location), words(problem)), [])
        if location not in held:
            held.append(location)
    return tuple(
        f"{', '.join(ranged(locations))}: {text}" if any_location else text
        for (any_location, text), locations in grouped.items()
    )


type Location = tuple[str | int, ...]
"""The parts of the location of a problem as the caller wrote them: arguments, positions, fields and mapping keys."""


@dataclass(frozen=True)
class Varying:
    """Locations that are equal apart from the position at `index`: the parts before it and the parts after it."""

    index: int
    before: Location
    after: Location


def ranged(locations: Sequence[Location]) -> list[str]:
    """
    Each location in dotted form. Locations that are equal apart from one position form a group. Inside a group,
    positions that follow each other in steps of one form one location with the range `<first>-<last>` at that
    position. A location joins the group of its first position that another location shares. The parts are in the
    order of the first location of each.
    """

    def groups_of(location: Location) -> list[tuple[Varying, int]]:
        """Each group that the location can join, with its position in that group."""
        found: list[tuple[Varying, int]] = []
        for index, part in enumerate(location):
            match part:
                case int():
                    found.append((Varying(index, location[:index], location[index + 1 :]), part))
                case str():
                    pass
                case _:
                    assert_never(part)
        return found

    shared = Counter(varying for location in locations for varying, _ in groups_of(location))
    parts: list[tuple[int, str]] = []
    grouped: dict[Varying, list[tuple[int, int]]] = {}
    for order, location in enumerate(locations):
        joined = next(((varying, position) for varying, position in groups_of(location) if shared[varying] > 1), None)
        match joined:
            case (varying, position):
                grouped.setdefault(varying, []).append((position, order))
            case None:
                parts.append((order, ".".join(str(part) for part in location)))
            case _:
                assert_never(joined)
    for varying, held in grouped.items():
        runs: list[list[tuple[int, int]]] = []
        for position, order in sorted(held):
            if runs and runs[-1][-1][0] == position - 1:
                runs[-1].append((position, order))
            else:
                runs.append([(position, order)])
        for run in runs:
            span = str(run[0][0]) if len(run) == 1 else f"{run[0][0]}-{run[-1][0]}"
            dotted = ".".join(str(part) for part in (*varying.before, span, *varying.after))
            parts.append((min(order for _, order in run), dotted))
    return [dotted for _, dotted in sorted(parts)]
