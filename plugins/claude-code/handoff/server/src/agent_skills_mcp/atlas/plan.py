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


def plan_problems(
    batches: Sequence[Batch], unplanned: Mapping[str, Unplanned], open_batches: Iterable[str]
) -> list[str]:
    """Empty when the plan is good."""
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
    return problems
