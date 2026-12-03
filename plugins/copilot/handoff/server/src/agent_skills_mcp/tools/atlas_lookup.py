"""
The lookup tools of an atlas. Each tool syncs the index, reads it and returns short lines of text.

An agent that reads these results pays for each token, so a result has one line per claim or row, and a
result that is longer than its bound is cut with a line that says how to ask a narrower question.
"""

import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, assert_never

from fastmcp.tools import Tool, ToolResult
from pydantic import Field

from agent_skills_mcp.atlas.index import (
    Found,
    State,
    claim_counts,
    claims_about,
    contents_of,
    downstream_of,
    find_things,
    index_tables,
    query_read_only,
    rules_in_force,
    upstream_of,
)
from agent_skills_mcp.atlas.refs import (
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
    key_of,
)
from agent_skills_mcp.atlas.render import claim_line, labelled, query_lines, schema_lines
from agent_skills_mcp.atlas.statements import Derivation, Gap, Missing, declared_by
from agent_skills_mcp.atlas.sync import synced_index
from agent_skills_mcp.models.atlas import AtlasDir
from agent_skills_mcp.text_tools import plain_tool

ThingKey = Annotated[
    str,
    Field(
        min_length=1,
        description="The key of one thing as atlas_find returns it: its kind, a colon and its path, "
        "such as field:crm/public/customer/email.",
    ),
]


class Direction(StrEnum):
    upstream = "upstream"
    downstream = "downstream"


@dataclass(frozen=True)
class Step:
    """
    One derivation of a trace and the thing it reaches. `hop` counts the derivations from the start of the trace
    up to this one.
    """

    hop: int
    found: Found
    reaches: Ref


def bounded(lines: Sequence[str], limit: int, narrow: str) -> list[str]:
    if len(lines) <= limit:
        return list(lines)
    return [*lines[:limit], f"({len(lines) - limit} more lines cut. {narrow})"]


def live_claims_about(index: sqlite3.Connection, key: str) -> list[Found]:
    """The claims about a thing that are neither rejected nor stale."""
    return [found for found in claims_about(index, key) if found.state not in {State.rejected, State.stale}]


def declared_ref(index: sqlite3.Connection, key: str) -> Ref | None:
    """The reference of a thing that a claim in force declares."""
    for found in live_claims_about(index, key):
        declared = declared_by(found.claim.statement)
        if declared is not None:
            return declared
    return None


def unknown_key(key: str) -> ToolResult:
    return ToolResult(
        content=f"The atlas declares no thing with the key {key!r}. Call atlas_find with part of its name to get its key.",
        is_error=True,
    )


def with_container(ref: Ref) -> set[str]:
    """A field also stands for its dataset, because what filters or joins a dataset shapes each of its fields."""
    match ref:
        case FieldRef():
            return {key_of(ref), key_of(ref.container)}
        case SystemRef() | CodebaseRef() | DatasetRef() | ProcessRef() | ConceptRef() | RuleRef():
            return {key_of(ref)}
        case _:
            assert_never(ref)


def as_derivations(found: list[Found]) -> list[tuple[Found, Derivation]]:
    parsed: list[tuple[Found, Derivation]] = []
    for item in found:
        match item.claim.statement:
            case Derivation() as derivation:
                parsed.append((item, derivation))
            case other:
                raise TypeError(f"expected a derivation, got {other.kind}")
    return parsed


def trace(start: Ref, derivations: list[tuple[Found, Derivation]], direction: Direction) -> list[Step]:
    """
    Order the derivations of a trace by their distance from the start, nearest first, so that each step
    starts where an earlier step ended.
    """

    def continues(derivation: Derivation, reached: Ref) -> bool:
        match direction:
            case Direction.upstream:
                return key_of(derivation.target) in with_container(reached)
            case Direction.downstream:
                return key_of(reached) in with_container(derivation.source)
            case _:
                assert_never(direction)

    def far_end(derivation: Derivation) -> Ref:
        match direction:
            case Direction.upstream:
                return derivation.source
            case Direction.downstream:
                return derivation.target
            case _:
                assert_never(direction)

    steps: list[Step] = []
    remaining: list[tuple[Found, Derivation]] = derivations
    frontier: list[Ref] = [start]
    hop = 0
    while frontier and remaining:
        hop += 1
        left: list[tuple[Found, Derivation]] = []
        frontier_next: list[Ref] = []
        for found, derivation in remaining:
            if any(continues(derivation, reached) for reached in frontier):
                step = Step(hop=hop, found=found, reaches=far_end(derivation))
                steps.append(step)
                frontier_next.append(step.reaches)
            else:
                left.append((found, derivation))
        remaining, frontier = left, frontier_next
    if remaining:
        raise RuntimeError(f"{len(remaining)} derivations of the trace from {key_of(start)} are not connected to it")
    return steps


def gaps_on(index: sqlite3.Connection, refs: list[Ref]) -> list[Found]:
    """The gaps in force that say a derivation of a thing, or of the dataset of a field, is not known."""
    keys = dict.fromkeys(key for ref in refs for key in sorted(with_container(ref)))
    return [
        found
        for key in keys
        for found in live_claims_about(index, key)
        if isinstance(found.claim.statement, Gap) and found.claim.statement.missing is Missing.derivation
    ]


def trace_lines(index: sqlite3.Connection, key: str, direction: Direction) -> ToolResult:
    start = declared_ref(index, key)
    if start is None:
        return unknown_key(key)
    match direction:
        case Direction.upstream:
            found = upstream_of(index, [key])
        case Direction.downstream:
            found = downstream_of(index, [key])
        case _:
            assert_never(direction)
    steps = trace(start, as_derivations(found), direction)
    reached = [start, *(step.reaches for step in steps)]
    step_lines = [f"step {step.hop}: {claim_line(step.found.claim, step.found.state)}" for step in steps]
    gap_lines = [f"gap: {claim_line(gap.claim, gap.state)}" for gap in gaps_on(index, reached)]
    if not step_lines and not gap_lines:
        return ToolResult(content=f"The atlas holds no {direction} derivation and no gap for {key}.")
    return ToolResult(
        content="\n".join(
            [
                *bounded(
                    step_lines,
                    40,
                    f"Call atlas_{direction} with a thing from the last step shown to follow the trace further.",
                ),
                *bounded(gap_lines, 20, "Call atlas_about with a thing of the trace to see its gaps."),
            ]
        )
    )


def look_up(atlas_dir: Path, read: Callable[[sqlite3.Connection], ToolResult]) -> ToolResult:
    """Refuse a missing or empty atlas, so that each tool reads only an atlas with records."""
    if not atlas_dir.is_dir():
        return ToolResult(
            content=f"{atlas_dir} is not a directory. Pass the atlas directory, which holds claims/, verdicts/ and readings/.",
            is_error=True,
        )
    with synced_index(atlas_dir) as index:
        if sum(claim_counts(index).values()) == 0:
            return ToolResult(
                content=f"The atlas at {atlas_dir} has no claims. Check the path, or build the atlas first.",
                is_error=True,
            )
        return read(index)


@plain_tool
def atlas_find(
    atlas_dir: AtlasDir,
    text: Annotated[str, Field(min_length=1, description="Part of a name. Letter case is ignored.")],
) -> ToolResult:
    """Find the keys of things whose own name, or a name that a claim gives them, holds the text. Returns one key per line."""

    def read(index: sqlite3.Connection) -> ToolResult:
        keys = find_things(index, text)
        if not keys:
            return ToolResult(content=f"No thing has a name that holds {text!r}. Try a shorter part or another name.")
        return ToolResult(content="\n".join(bounded(keys, 50, "Give a longer part of the name.")))

    return look_up(atlas_dir, read)


@plain_tool
def atlas_about(atlas_dir: AtlasDir, key: ThingKey) -> ToolResult:
    """
    List every claim about the thing with this key: declaration, names, descriptions, meanings, accesses,
    derivations, rule scopes and gaps. Returns one line per claim, `claim state: statement | citation`, then one
    line per contained thing, such as each field of a dataset with its data type or each dataset of a system.
    """

    def read(index: sqlite3.Connection) -> ToolResult:
        found = claims_about(index, key)
        if not found:
            return unknown_key(key)
        claim_lines = [claim_line(item.claim, item.state) for item in found]
        contained_lines = [
            f"contains {labelled(contained.key, contained.data_types, (), ())}" for contained in contents_of(index, key)
        ]
        return ToolResult(
            content="\n".join(
                [
                    *bounded(
                        claim_lines, 60, "Select from the claim and mention tables with atlas_query to filter by kind."
                    ),
                    *bounded(
                        contained_lines,
                        200,
                        f"Select from the thing table with atlas_query where container = '{key}' and a filter on name.",
                    ),
                ]
            )
        )

    return look_up(atlas_dir, read)


@plain_tool
def atlas_upstream(atlas_dir: AtlasDir, key: ThingKey) -> ToolResult:
    """
    Trace where the data of a dataset or field key comes from; a field also follows the derivations of its dataset.
    Returns one line per derivation, `step N: claim state: target <- source (transformation) | citation`, nearest
    step first, then each gap where the trace stops. identity is an unchanged copy or a rename, transformation and
    aggregation compute the value, and the other transformations only decide which rows or values pass.
    """
    return look_up(atlas_dir, lambda index: trace_lines(index, key, Direction.upstream))


@plain_tool
def atlas_downstream(atlas_dir: AtlasDir, key: ThingKey) -> ToolResult:
    """
    Trace what is derived from a dataset or field key; a dataset includes its fields.
    Returns one line per derivation, `step N: claim state: target <- source (transformation) | citation`, nearest
    step first, then each gap on what it reaches. identity is an unchanged copy or a rename, transformation and
    aggregation compute the value, and the other transformations only decide which rows or values pass.
    """
    return look_up(atlas_dir, lambda index: trace_lines(index, key, Direction.downstream))


@plain_tool
def atlas_rules(atlas_dir: AtlasDir, key: ThingKey) -> ToolResult:
    """
    List the rules in force for the thing with this key, from its own scopes, its containers and the things its data
    comes from. Returns per rule a line with its status (required: a query must apply it; holds: the data already
    satisfies it), then the claim that declares its expression, then the claims of the nearest scopes that decide.
    """

    def read(index: sqlite3.Connection) -> ToolResult:
        if declared_ref(index, key) is None:
            return unknown_key(key)
        lines: list[str] = []
        for in_force in rules_in_force(index, key):
            declarations = [
                found
                for found in live_claims_about(index, in_force.rule)
                if declared_by(found.claim.statement) is not None
            ]
            lines.append(f"{in_force.rule} {in_force.status}")
            lines.extend(f"  {claim_line(found.claim, found.state)}" for found in declarations)
            if not declarations:
                lines.append("  no declaration in force")
            lines.extend(f"  decided by {claim_line(found.claim, found.state)}" for found in in_force.decided_by)
        if not lines:
            return ToolResult(content=f"No rule reaches {key}.")
        return ToolResult(content="\n".join(bounded(lines, 60, "Ask for a field or a dataset instead of a system.")))

    return look_up(atlas_dir, read)


@plain_tool
def atlas_query(
    atlas_dir: AtlasDir,
    sql: Annotated[str, Field(description="One read-only SQLite statement on the tables that atlas_schema lists.")],
) -> ToolResult:
    """
    Run one read-only SQL statement on the atlas index. Returns a header line and one line per row, at most 50 rows,
    with values separated by ' | '.
    """

    def read(index: sqlite3.Connection) -> ToolResult:
        try:
            result = query_read_only(index, sql, 50)
        except sqlite3.DatabaseError as error:
            return ToolResult(
                content=f"The index refused the SQL: {error}. Call atlas_schema for the tables and columns, "
                "and send one select statement.",
                is_error=True,
            )
        width = 300
        rendered = query_lines(result)
        lines = [line if len(line) <= width else f"{line[:width]} …" for line in rendered]
        notes = [
            *(("Narrow the query with a where clause, a limit or an aggregate.",) if result.truncated else ()),
            *(("Long rows were cut. Select fewer or shorter columns.",) if lines != list(rendered) else ()),
        ]
        return ToolResult(content="\n".join([*lines, *notes]))

    return look_up(atlas_dir, read)


@plain_tool
def atlas_schema(atlas_dir: AtlasDir) -> ToolResult:
    """List the tables of the atlas index with their columns, for atlas_query. Returns one line per table."""

    def read(index: sqlite3.Connection) -> ToolResult:
        note = (
            "Tables other than claim, mention, reading, verdict and source_file hold only claims that are neither "
            "rejected nor stale. Join claim on claim.id = <table>.claim for the state and the citation."
        )
        return ToolResult(content="\n".join([*schema_lines(index_tables(index)), note]))

    return look_up(atlas_dir, read)


ATLAS_LOOKUP_TOOLS: list[Tool] = [
    atlas_find,
    atlas_about,
    atlas_upstream,
    atlas_downstream,
    atlas_rules,
    atlas_query,
    atlas_schema,
]
