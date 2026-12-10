from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from agent_skills_mcp.atlas.ledger import Unplanned


class Slice(BaseModel):
    """Lines of one document."""

    model_config = ConfigDict(frozen=True)

    document: str
    first_line: PositiveInt
    last_line: PositiveInt


class Batch(BaseModel):
    """Slices one agent works, in order."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    slices: tuple[Slice, ...] = Field(min_length=1)


def line_ranges(numbers: Iterable[int]) -> str:
    """1-3, 7."""
    ranges: list[list[int]] = []
    for number in sorted(numbers):
        if ranges and ranges[-1][1] == number - 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return ", ".join(str(first) if first == last else f"{first}-{last}" for first, last in ranges)


def slice_problems(document: Unplanned, slices: Sequence[Slice]) -> list[str]:
    """Slices in range, apart, off the planned lines, and over every waiting line."""
    count = len(document.lines)
    name = document.document
    problems = [
        f"{name} lines {piece.first_line}-{piece.last_line} are not in 1-{count}"
        for piece in slices
        if piece.first_line > piece.last_line or piece.last_line > count
    ]
    ordered = sorted(slices, key=lambda piece: (piece.first_line, piece.last_line))
    problems.extend(
        f"{name} lines {before.first_line}-{before.last_line} and {after.first_line}-{after.last_line} overlap"
        for before, after in pairwise(ordered)
        if after.first_line <= before.last_line
    )
    covered = {line for piece in slices for line in range(piece.first_line, piece.last_line + 1)}
    planned = covered & document.planned
    if planned:
        problems.append(f"{name} lines {line_ranges(planned)} are planned already")
    missing = [number for number in document.waiting if number not in covered]
    if missing:
        problems.append(f"{name} lines {line_ranges(missing)} are in no slice")
    return problems


def within_budget(unplanned: Sequence[Unplanned], budget: int | None) -> int:
    """
    The count of leading documents within the budget: every document without a budget, else the longest prefix
    whose waiting lines are at most the budget, and at least one document when there is one.
    """
    if budget is None:
        return len(unplanned)
    lines = 0
    for count, document in enumerate(unplanned):
        lines += len(document.waiting)
        if lines > budget:
            return max(count, 1)
    return len(unplanned)


def plan_problems(
    batches: Sequence[Batch],
    unplanned: Mapping[str, Unplanned],
    without_part: int,
    open_batches: Iterable[str],
    *,
    budget: int | None,
    extract_open: bool,
) -> list[str]:
    """
    Empty when the plan is good. With a budget, one plan holds the whole run: at most the budget, or one document.
    `without_part`: the count of the waiting files of tracked repos that belong to no part.
    """
    names = [batch.name for batch in batches]
    problems = [f"batch {name} is named twice" for name in sorted({name for name in names if names.count(name) > 1})]
    still_open = set(open_batches)
    problems.extend(f"batch {name} has open tasks" for name in dict.fromkeys(names) if name in still_open)
    by_document: defaultdict[str, list[Slice]] = defaultdict(list)
    for batch in batches:
        for piece in batch.slices:
            by_document[piece.document].append(piece)
    for document, slices in by_document.items():
        match unplanned.get(document):
            case None:
                problems.append(f"{document} is not waiting for a plan: call atlas_map")
            case Unplanned() as found:
                problems.extend(slice_problems(found, slices))
    if without_part:
        problems.append(
            f"{without_part} waiting files of tracked repos belong to no part: declare the parts that cover them "
            "with atlas_declare; atlas_survey counts the files that no part covers"
        )
    if problems or budget is None:
        return problems
    if extract_open:
        return ["a budget is set and extract tasks are open: with a budget, one call of atlas_plan plans the whole run"]
    lines = sum(len(unplanned[document].waiting) for document in by_document)
    if len(by_document) > 1 and lines > budget:
        return [
            f"the plan holds {lines} lines: the budget of one run is {budget} lines. "
            "Plan only the documents that atlas_map lists within the budget"
        ]
    return []
