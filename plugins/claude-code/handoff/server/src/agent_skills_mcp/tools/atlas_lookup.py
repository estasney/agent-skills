"""
The lookup tools of an atlas. Each tool syncs the index, reads it and returns short lines of text.

An agent that reads these results pays for each token, so a result has one line per claim or row, and a
result that is longer than its bound is cut with a line that says how to ask a narrower question.
"""

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, assert_never

from fastmcp.tools import Tool, ToolResult
from pydantic import Field
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from agent_skills_mcp.atlas.claims import Claim, Passage, Report
from agent_skills_mcp.atlas.db import AtlasDatabase, AtlasDatabases, time_bound
from agent_skills_mcp.atlas.index import (
    Found,
    State,
    claim_counts,
    claims_about,
    contents_of,
    deciding_people,
    downstream_of,
    find_things,
    index_tables,
    query_read_only,
    relationships_of_fields,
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
from agent_skills_mcp.atlas.render import bracketed, cite, describe, labelled, query_lines, schema_lines
from agent_skills_mcp.atlas.statements import (
    Access,
    AccessMode,
    AnyStatement,
    CodebaseDeclaration,
    ConceptDeclaration,
    ConceptRelation,
    DatasetDeclaration,
    Derivation,
    Description,
    FieldDeclaration,
    Formula,
    Gap,
    Meaning,
    Missing,
    Name,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
    declared_by,
)
from agent_skills_mcp.atlas.sync import load_new_records
from agent_skills_mcp.deps import GetAtlasDatabasesDep, GetServerSettingsDep
from agent_skills_mcp.models.atlas import AtlasDir, QueryParameters, ThingKey
from agent_skills_mcp.settings import AtlasSettings, ServerSettings
from agent_skills_mcp.text_tools import plain_tool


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
    by: ProcessRef | None


@dataclass(frozen=True)
class Stated:
    """One claim of a fact. `detail` is what this claim adds to the fact, such as the process of a derivation."""

    found: Found
    detail: str


@dataclass(frozen=True)
class Line:
    """One line of a result: a fact with the claims that state it, or plain text if `stated` is empty."""

    text: str
    stated: tuple[Stated, ...]


def fact_and_detail(statement: AnyStatement) -> tuple[str, str]:
    """
    Claims that differ only in the process or the expression of a derivation state one fact. The two parts are
    printed once per claim, after the fact.
    """
    match statement:
        case Derivation():
            process = "" if statement.process is None else f"by {key_of(statement.process)}"
            fact = f"{key_of(statement.target)} <- {key_of(statement.source)} ({statement.transformation.value})"
            return fact, f"{process}{bracketed(statement.expression)}".strip()
        case (
            SystemDeclaration()
            | CodebaseDeclaration()
            | DatasetDeclaration()
            | FieldDeclaration()
            | ProcessDeclaration()
            | ConceptDeclaration()
            | RuleDeclaration()
            | Name()
            | Description()
            | Access()
            | Meaning()
            | ConceptRelation()
            | Relationship()
            | RuleScope()
            | Formula()
            | Gap()
        ):
            return describe(statement), ""
        case _:
            assert_never(statement)


def facts(found: Iterable[tuple[str, Found]]) -> list[Line]:
    """One line per prefix and fact, in the order of the first claim of each, with every claim that states it."""
    grouped: dict[str, list[Stated]] = {}
    for prefix, item in found:
        fact, detail = fact_and_detail(item.claim.statement)
        grouped.setdefault(f"{prefix}{fact}", []).append(Stated(found=item, detail=detail))
    return [Line(text=text, stated=tuple(stated)) for text, stated in grouped.items()]


def plain(texts: Iterable[str]) -> list[Line]:
    return [Line(text=text, stated=()) for text in texts]


def bounded(lines: Sequence[Line], limit: int, narrow: str) -> list[Line]:
    if len(lines) <= limit:
        return list(lines)
    return [*lines[:limit], Line(text=f"({len(lines) - limit} more lines cut. {narrow})", stated=())]


def rendered(lines: Sequence[Line], decided_by: Mapping[str, str]) -> str:
    """
    Each fact, then its claims as `id state, detail, citation`, separated by semicolons. A state that a person's
    verdict decided is followed by `by person` and the person's name, from `decided_by` by claim id. An unverified
    state is followed by its producer, so that a claim of a verifier stands apart from one of an extractor. The first
    citation of a document gives its revision and later ones leave it out, unless the result cites the document at
    two revisions.
    """
    revisions: defaultdict[str, set[str]] = defaultdict(set)
    for line in lines:
        for stated in line.stated:
            match stated.found.claim.evidence:
                case Passage(document=document, revision=revision):
                    revisions[document].add(revision)
                case Report():
                    pass
                case _:
                    assert_never(stated.found.claim.evidence)
    shown: set[str] = set()

    def citation(claim: Claim) -> str:
        match claim.evidence:
            case Passage() as passage if passage.document in shown and len(revisions[passage.document]) == 1:
                return f"{passage.document}#L{passage.first_line}-L{passage.last_line}"
            case Passage() as passage:
                shown.add(passage.document)
                return cite(claim)
            case Report():
                return cite(claim)
            case _:
                assert_never(claim.evidence)

    def state_text(found: Found) -> str:
        person = decided_by.get(found.claim.id)
        if person is not None:
            return f"{found.state} by person {person}"
        match found.state:
            case State.unverified:
                producer = found.claim.producer
                return f"{found.state} by {producer.kind} {producer.name}"
            case State.upheld | State.rejected | State.contested | State.stale:
                return found.state
            case _:
                assert_never(found.state)

    def claims(stated: tuple[Stated, ...]) -> str:
        return "; ".join(
            ", ".join(
                [
                    f"{item.found.claim.id} {state_text(item.found)}",
                    *([item.detail] if item.detail else []),
                    citation(item.found.claim),
                ]
            )
            for item in stated
        )

    return "\n".join(line.text if not line.stated else f"{line.text} | {claims(line.stated)}" for line in lines)


def answer(index: Connection, lines: Sequence[Line]) -> ToolResult:
    """The rendered lines, with the person who decided each claim whose state a person's verdict decided."""
    claim_ids = {stated.found.claim.id for line in lines for stated in line.stated}
    return ToolResult(content=rendered(lines, deciding_people(index, claim_ids)))


def live_claims_about(index: Connection, key: str) -> list[Found]:
    """The claims about a thing that are neither rejected nor stale."""
    return [found for found in claims_about(index, key) if found.state not in {State.rejected, State.stale}]


def declared_ref(index: Connection, key: str) -> Ref | None:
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
                step = Step(hop=hop, found=found, reaches=far_end(derivation), by=derivation.process)
                steps.append(step)
                frontier_next.append(step.reaches)
            else:
                left.append((found, derivation))
        remaining, frontier = left, frontier_next
    if remaining:
        raise RuntimeError(f"{len(remaining)} derivations of the trace from {key_of(start)} are not connected to it")
    return steps


def stops_trace(statement: AnyStatement) -> bool:
    """
    A gap that says where a trace stops: the derivation of a dataset or field is not known, or a process reads
    or writes data that the source does not show.
    """
    match statement:
        case Gap(subject=ProcessRef(), missing=Missing.derivation | Missing.access):
            return True
        case Gap(subject=DatasetRef() | FieldRef(), missing=Missing.derivation):
            return True
        case (
            Gap()
            | SystemDeclaration()
            | CodebaseDeclaration()
            | DatasetDeclaration()
            | FieldDeclaration()
            | ProcessDeclaration()
            | ConceptDeclaration()
            | RuleDeclaration()
            | Name()
            | Description()
            | Derivation()
            | Access()
            | Meaning()
            | ConceptRelation()
            | Relationship()
            | RuleScope()
            | Formula()
        ):
            return False
        case _:
            assert_never(statement)


def processes_with_access(found: Iterable[Found], assets: AbstractSet[str], mode: AccessMode) -> list[ProcessRef]:
    """The processes that the claims say read or write, as `mode` says, one of the assets."""
    processes: list[ProcessRef] = []
    for item in found:
        match item.claim.statement:
            case Access(process=process, asset=asset, mode=access_mode):
                if access_mode is mode and key_of(asset) in assets:
                    processes.append(process)
            case (
                SystemDeclaration()
                | CodebaseDeclaration()
                | DatasetDeclaration()
                | FieldDeclaration()
                | ProcessDeclaration()
                | ConceptDeclaration()
                | RuleDeclaration()
                | Name()
                | Description()
                | Derivation()
                | Meaning()
                | ConceptRelation()
                | Relationship()
                | RuleScope()
                | Formula()
                | Gap()
            ):
                pass
            case _:
                assert_never(item.claim.statement)
    return processes


def trace_gaps(index: Connection, steps: list[Step], reached: list[Ref], direction: Direction) -> list[Found]:
    """
    The gaps in force where the trace stops: on each thing it reached or the dataset of such a field, on each
    process of its steps, and on each process that writes what it reached (upstream) or reads it (downstream).
    """
    match direction:
        case Direction.upstream:
            mode = AccessMode.write
        case Direction.downstream:
            mode = AccessMode.read
        case _:
            assert_never(direction)
    assets = {key for ref in reached for key in with_container(ref)}
    accessing = processes_with_access(
        (found for key in sorted(assets) for found in live_claims_about(index, key)), assets, mode
    )
    processes = [*(step.by for step in steps if step.by is not None), *accessing]
    keys = dict.fromkeys([*(key for ref in reached for key in sorted(with_container(ref))), *map(key_of, processes)])
    return [found for key in keys for found in live_claims_about(index, key) if stops_trace(found.claim.statement)]


def trace_lines(index: Connection, key: str, direction: Direction, settings: AtlasSettings) -> ToolResult:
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
    step_lines = facts((f"step {step.hop}: ", step.found) for step in steps)
    gap_lines = facts(("gap: ", gap) for gap in trace_gaps(index, steps, reached, direction))
    if not step_lines and not gap_lines:
        return ToolResult(content=f"The atlas holds no {direction} derivation and no gap for {key}.")
    return answer(
        index,
        [
            *bounded(
                step_lines,
                settings.listed_steps,
                f"Call atlas_{direction} with a thing from the last step shown to follow the trace further.",
            ),
            *bounded(gap_lines, settings.listed_gaps, "Call atlas_about with a thing of the trace to see its gaps."),
        ],
    )


def missing_atlas(atlas_dir: Path) -> ToolResult:
    """The refusal of an atlas directory that does not exist, for the build tools and the lookup tools."""
    return ToolResult(
        content=f"{atlas_dir} is not a directory. Pass the atlas directory, which holds claims/, verdicts/ and "
        "readings/. To start an atlas, create the directory and run `git init` in it, then call the tool again.",
        is_error=True,
    )


def synced_atlas(atlas_dir: Path, databases: AtlasDatabases) -> AtlasDatabase | ToolResult:
    """
    The database of the atlas directory, with every record loaded into its index, or the refusal of a missing or
    empty atlas, so that each tool reads only an atlas with records.
    """
    if not atlas_dir.is_dir():
        return missing_atlas(atlas_dir)
    database = databases.open(atlas_dir)
    load_new_records(database, atlas_dir)
    with database.reader.connect() as index:
        claims = sum(claim_counts(index).values())
    if claims == 0:
        return ToolResult(
            content=f"The atlas at {atlas_dir} has no claims. Check the path, or build the atlas first.",
            is_error=True,
        )
    return database


def look_up(atlas_dir: Path, databases: AtlasDatabases, read: Callable[[Connection], ToolResult]) -> ToolResult:
    """
    `read` runs after the sync committed, in one transaction of the reader engine, so that all its queries see one
    state of the index and no writer waits for it.
    """
    match synced_atlas(atlas_dir, databases):
        case ToolResult() as refusal:
            return refusal
        case AtlasDatabase() as database:
            with database.reader.begin() as index:
                return read(index)
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_find(
    atlas_dir: AtlasDir,
    text: Annotated[
        str,
        Field(
            min_length=1,
            description="Part of a name. Letter case is ignored, and a space, '_' and '-' match each other.",
        ),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """Find the keys of things whose own name, or a name that a claim gives them, holds the text. Returns one key per line."""

    def read(index: Connection) -> ToolResult:
        keys = find_things(index, text)
        if not keys:
            return ToolResult(content=f"No thing has a name that holds {text!r}. Try a shorter part or another name.")
        return answer(index, bounded(plain(keys), settings.atlas.listed_matches, "Give a longer part of the name."))

    return look_up(atlas_dir, databases, read)


@plain_tool
def atlas_about(
    atlas_dir: AtlasDir,
    key: ThingKey,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    List every claim about the thing with this key that is not rejected: declaration, names, descriptions, meanings,
    accesses, derivations, rule scopes and gaps, and for a dataset the relationships of its fields. Returns one line
    per fact, `fact | claim state, citation`, with the claims that state the same fact separated by semicolons, then
    `contains:` and one line per contained thing, such as each field of a dataset with its data type or each dataset
    and process of a system, then the count of rejected claims left out. A state that a person decided names the
    person, and an unverified state names its producer. A document's revision is given at its first citation only.
    """

    def read(index: Connection) -> ToolResult:
        own = claims_about(index, key)
        if not own:
            return unknown_key(key)
        own_ids = {item.claim.id for item in own}
        about = [*own, *(item for item in relationships_of_fields(index, key) if item.claim.id not in own_ids)]
        found = [item for item in about if item.state is not State.rejected]
        rejected = len(about) - len(found)
        contained = [labelled(thing.key, thing.data_types, (), ()) for thing in contents_of(index, key)]
        contained_lines = [
            *plain(["contains:"] if contained else []),
            *bounded(
                plain(f"  {text}" for text in contained),
                settings.atlas.listed_contents,
                "Select from the thing table with atlas_query where container = :container and a filter on name, "
                f"with parameters {json.dumps({'container': key})}.",
            ),
        ]
        return answer(
            index,
            [
                *bounded(
                    facts(("", item) for item in found),
                    settings.atlas.listed_facts,
                    "Select from the claim and mention tables with atlas_query to filter by kind, "
                    "with the key and the kind in parameters.",
                ),
                *contained_lines,
                *plain([f"({rejected} rejected claims left out)"] if rejected else []),
            ],
        )

    return look_up(atlas_dir, databases, read)


@plain_tool
def atlas_upstream(
    atlas_dir: AtlasDir,
    key: ThingKey,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Trace where the data of a dataset or field key comes from; a field also follows the derivations of its dataset.
    Returns one line per derivation, `step N: target <- source (transformation) | claim state, by process
    [expression], citation`, nearest step first, with the claims that state it separated by semicolons, then each gap
    where the trace stops, on a thing it reached or on a process that does a step or writes what it reached.
    A state that a person decided names the person. A document's revision is given at its first citation only.
    identity is an unchanged copy or a rename, transformation and aggregation compute the value, and the other
    transformations only decide which rows or values pass.
    """
    return look_up(atlas_dir, databases, lambda index: trace_lines(index, key, Direction.upstream, settings.atlas))


@plain_tool
def atlas_downstream(
    atlas_dir: AtlasDir,
    key: ThingKey,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Trace what is derived from a dataset or field key; a dataset includes its fields.
    Returns one line per derivation, `step N: target <- source (transformation) | claim state, by process
    [expression], citation`, nearest step first, with the claims that state it separated by semicolons, then each gap
    on a thing it reaches or on a process that does a step or reads what it reaches. A state that a person decided
    names the person. A document's revision is given at its first citation only. identity is an unchanged copy or a
    rename, transformation and aggregation compute the value, and the other transformations only decide which rows
    or values pass.
    """
    return look_up(atlas_dir, databases, lambda index: trace_lines(index, key, Direction.downstream, settings.atlas))


@plain_tool
def atlas_rules(
    atlas_dir: AtlasDir,
    key: ThingKey,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    List the rules in force for the thing with this key, from its own scopes, its containers and the things its data
    comes from. Returns per rule a line with its status (required: a query must apply it; holds: the data already
    satisfies it), then the declaration with its expression, then the nearest scopes that decide, each as
    `fact | claim state, citation`. A state that a person decided names the person. A document's revision is given
    at its first citation only.
    """

    def read(index: Connection) -> ToolResult:
        if declared_ref(index, key) is None:
            return unknown_key(key)
        lines: list[Line] = []
        for in_force in rules_in_force(index, key):
            declarations = facts(
                ("  ", found)
                for found in live_claims_about(index, in_force.rule)
                if declared_by(found.claim.statement) is not None
            )
            lines.extend(
                [
                    *plain([f"{in_force.rule} {in_force.status}"]),
                    *(declarations or plain(["  no declaration in force"])),
                    *facts(("  decided by ", found) for found in in_force.decided_by),
                ]
            )
        if not lines:
            return ToolResult(content=f"No rule reaches {key}.")
        return answer(
            index, bounded(lines, settings.atlas.listed_facts, "Ask for a field or a dataset instead of a system.")
        )

    return look_up(atlas_dir, databases, read)


@plain_tool
def atlas_query(
    atlas_dir: AtlasDir,
    sql: Annotated[
        str,
        Field(
            description="One select statement in SQLite on the tables that atlas_schema lists, with no quoted text. "
            "Name each value, such as a key, a state or a name pattern, as :name, as in `where key = :key`."
        ),
    ],
    parameters: QueryParameters,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Run one select statement on the atlas index, with each value in parameters. Returns a header line and one line
    per row, at most 50 rows, with values separated by ' | '. A statement that runs too long is stopped.
    """
    match synced_atlas(atlas_dir, databases):
        case ToolResult() as refusal:
            return refusal
        case AtlasDatabase() as database:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    bound = settings.atlas.query_time
    try:
        with database.reader.connect() as connection, time_bound(connection, bound):
            result = query_read_only(connection, sql, parameters, settings.atlas.query_rows)
    except ValueError as error:
        return ToolResult(content=str(error), is_error=True)
    except TimeoutError:
        return ToolResult(
            content=f"The SQL ran longer than {bound.total_seconds():g} seconds and was stopped. Narrow the query "
            "with a where clause on a key or a limit, and give a recursive common table expression a condition that ends it.",
            is_error=True,
        )
    except DBAPIError as error:
        return ToolResult(
            content=f"The index refused the SQL: {str(error.orig).rstrip('.')}. Call atlas_schema for the tables and columns, "
            "and send one select statement. A double-quoted word is a name: put each value in parameters.",
            is_error=True,
        )
    width = settings.atlas.query_line_width
    rendered = query_lines(result)
    lines = [line if len(line) <= width else f"{line[:width]} …" for line in rendered]
    notes = [
        *(("Narrow the query with a where clause, a limit or an aggregate.",) if result.truncated else ()),
        *(("Long rows were cut. Select fewer or shorter columns.",) if lines != list(rendered) else ()),
    ]
    return ToolResult(content="\n".join([*lines, *notes]))


@plain_tool
def atlas_schema(atlas_dir: AtlasDir, databases: AtlasDatabases = GetAtlasDatabasesDep) -> ToolResult:
    """
    List the tables of the atlas index with their columns, for atlas_query. Returns one line per table, followed by
    indented lines with the comments of the table and of its columns.
    """
    match synced_atlas(atlas_dir, databases):
        case ToolResult() as refusal:
            return refusal
        case AtlasDatabase():
            note = (
                "Tables other than claim, mention, reading, verdict and source_file hold only claims that are neither "
                "rejected nor stale. Join claim on claim.id = <table>.claim for the state and the citation."
            )
            return ToolResult(content="\n".join([*schema_lines(index_tables()), note]))
        case _ as unreachable:
            assert_never(unreachable)


ATLAS_LOOKUP_TOOLS: list[Tool] = [
    atlas_find,
    atlas_about,
    atlas_upstream,
    atlas_downstream,
    atlas_rules,
    atlas_query,
    atlas_schema,
]
