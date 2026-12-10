import asyncio
import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, assert_never

from fastmcp.tools import Tool, ToolResult
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DBAPIError

from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Found, Inference, Rejected, State, Upheld
from agent_skills_mcp.atlas.concept_matches import ConceptMatches, Proposal, find_concept_matches
from agent_skills_mcp.atlas.cycles import cycles_of
from agent_skills_mcp.atlas.db import time_bound
from agent_skills_mcp.atlas.index import (
    RuleInForce,
    claim_counts,
    claims_about,
    claims_with_ids,
    contents_of,
    count_assets,
    downstream_of,
    index_tables,
    joins_and_keys_of_fields,
    query_read_only,
    read_field_data_types,
    read_home_glossaries,
    read_joins_between,
    read_meaning_gaps,
    read_merges,
    read_supports,
    rules_in_force,
    things_inside,
    unrecognized_about,
    upstream_of,
    upstream_trace_stops,
)
from agent_skills_mcp.atlas.merges import Merges, kept_statement
from agent_skills_mcp.atlas.precedence import SingleValuedField, in_field_order, single_valued_fields
from agent_skills_mcp.atlas.projects import add_project, project_of
from agent_skills_mcp.atlas.refs import (
    CategoryRef,
    ClassificationRef,
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    GlossaryRef,
    NamespaceRef,
    OpenRef,
    PartRef,
    PersonRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
    key_of,
)
from agent_skills_mcp.atlas.render import (
    bracketed,
    cite,
    describe,
    labelled,
    one_line,
    query_lines,
    schema_lines,
    stops_text,
)
from agent_skills_mcp.atlas.search import (
    FoundKeys,
    ThingIndex,
    explain_match,
    find_keys,
    find_order,
    read_statements_about,
    search_kind,
)
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AccessMode,
    AnyStatement,
    Authority,
    Cardinality,
    ClassificationAssignment,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    ConceptRelationKind,
    DatasetIndex,
    Declaration,
    Derivation,
    Description,
    ForeignKey,
    Formula,
    Gap,
    KindOfSystem,
    Match,
    Meaning,
    Missing,
    Name,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PersonRole,
    PrimaryKey,
    Relationship,
    RuleDeclaration,
    RuleScope,
    RuleStatus,
    SameAs,
    SystemDeclaration,
    Usage,
    declared_by,
)
from agent_skills_mcp.atlas.support import CitedInference, CitedPassage, CitedReport, Speaker, Support, UnreadBasis
from agent_skills_mcp.deps import GetReaderDep, GetServerSettingsDep, GetThingIndexDep, GetWriterDep
from agent_skills_mcp.models.atlas import AnyProjectId, QueryParameters, ThingKey
from agent_skills_mcp.models.base import AbsolutePath
from agent_skills_mcp.settings import AtlasSettings, ServerSettings
from agent_skills_mcp.text_tools import plain_tool
from agent_skills_mcp.tools.atlas_build import unknown_project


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
    field: SingleValuedField | None
    """The single-valued field whose value the fact is, as the export selects one value. None: the fact adds."""


def sole_field(statement: AnyStatement) -> SingleValuedField | None:
    """The single-valued field of a statement that gives at most one. A statement that gives several is split."""
    match single_valued_fields(statement):
        case ():
            return None
        case (field,):
            return field
        case fields:
            raise ValueError(f"a {statement.kind} statement gives {len(fields)} fields a value: state one per line")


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
            Declaration()
            | Name()
            | Description()
            | Access()
            | Meaning()
            | ConceptRelation()
            | ConceptGlossary()
            | ConceptCategory()
            | Abbreviation()
            | Usage()
            | KindOfSystem()
            | Owner()
            | PersonRole()
            | Authority()
            | PrimaryKey()
            | ForeignKey()
            | DatasetIndex()
            | ClassificationAssignment()
            | Relationship()
            | RuleScope()
            | Formula()
            | Gap()
            | OpenFieldValue()
            | OpenRelation()
            | SameAs()
        ):
            return describe(statement), ""
        case _:
            assert_never(statement)


def written_first[T](items: Iterable[T], found: Callable[[T], Found]) -> list[T]:
    """The items whose claim a source writes, then those whose claim the atlas inferred, each in their order."""
    return sorted(items, key=lambda item: isinstance(found(item).claim.evidence, Inference))


def group_lines(stated: Iterable[tuple[str, Stated]]) -> list[Line]:
    """
    First-claim order. A statement that a source writes comes before an inferred one: in a line and among the
    lines.
    """
    lines: dict[str, list[Stated]] = {}
    for text, item in written_first(stated, lambda pair: pair[1].found):
        lines.setdefault(text, []).append(item)
    return [Line(text=text, stated=tuple(items)) for text, items in lines.items()]


def facts(found: Iterable[tuple[str, Found]]) -> list[Line]:
    """One line per prefix and fact, in the order of the first claim of each, with every claim that states it."""

    def stated(prefix: str, item: Found) -> list[tuple[str, Stated]]:
        statement = item.claim.statement
        match statement:
            case ConceptDeclaration(ref=ref, name=name, definition=definition) if (
                name is not None or definition is not None
            ):
                # The name and the definition are two fields, each selected on its own, as in the export.
                facets = (
                    (f"declared {key_of(ref)} named {name!r}", name is not None),
                    (f"declared {key_of(ref)}: {definition}", definition is not None),
                )
                fields = iter(single_valued_fields(statement))
                return [
                    (f"{prefix}{fact}", Stated(found=item, detail="", field=next(fields)))
                    for fact, given in facets
                    if given
                ]
            case (
                SystemDeclaration(ref=ref, name=str() as name, part_of=SystemRef())
                | RuleDeclaration(ref=ref, name=str() as name)
            ):
                # The name as written is a field of its own, selected apart from the others, as in the export.
                other, written = single_valued_fields(statement)
                return [
                    (f"{prefix}{describe(statement.model_copy(update={'name': None}))}", Stated(item, "", other)),
                    (f"{prefix}declared {key_of(ref)} named {name!r}", Stated(item, "", written)),
                ]
            case OpenDeclaration(ref=ref, name=name, home=home) if home is not None:
                # The home is a field of its own, selected apart from the name, as in the export.
                named, placed = single_valued_fields(statement)
                return [
                    (f"{prefix}declared {key_of(ref)} named {name!r}", Stated(item, "", named)),
                    (f"{prefix}{key_of(ref)} is in {key_of(home)}", Stated(item, "", placed)),
                ]
            case _:
                fact, detail = fact_and_detail(statement)
                return [(f"{prefix}{fact}", Stated(found=item, detail=detail, field=sole_field(statement)))]

    return group_lines(line for prefix, item in found for line in stated(prefix, item))


def plain(texts: Iterable[str]) -> list[Line]:
    return [Line(text=text, stated=()) for text in texts]


def bounded(lines: Sequence[Line], limit: int, narrow: str) -> list[Line]:
    if len(lines) <= limit:
        return list(lines)
    return [*lines[:limit], Line(text=f"({len(lines) - limit} more lines cut. {narrow})", stated=())]


def in_choice_order(
    stated: Sequence[Stated], field: SingleValuedField, supports: Mapping[ClaimId, Support]
) -> list[Stated]:
    """The claims of one single-valued field in the order of the field, as the export orders them."""
    claims = list(dict.fromkeys(item.found.claim.id for item in stated))
    places = {
        support.claim.id: place
        for place, support in enumerate(in_field_order((supports[claim] for claim in claims), field))
    }
    return sorted(stated, key=lambda item: places[item.found.claim.id])


def by_precedence(lines: Sequence[Line], supports: Mapping[ClaimId, Support]) -> list[Line]:
    """
    The lines of the values of one single-valued field, and the claims of each, in the order of the rule that
    selects one value: the selected value first. Each such line takes a place that one of them held.
    """
    places: defaultdict[SingleValuedField, list[int]] = defaultdict(list)
    for place, line in enumerate(lines):
        field = line.stated[0].field if line.stated else None
        if field is not None:
            places[field].append(place)
    ordered = list(lines)
    for field, held in places.items():
        values = [
            replace(lines[place], stated=tuple(in_choice_order(lines[place].stated, field, supports))) for place in held
        ]
        leading = in_choice_order([line.stated[0] for line in values], field, supports)
        values.sort(key=lambda line: leading.index(line.stated[0]))
        for place, line in zip(held, values, strict=True):
            ordered[place] = line
    return ordered


def bounded_in_order(lines: Sequence[Line], supports: Mapping[ClaimId, Support], limit: int, narrow: str) -> list[Line]:
    """
    The lines in the order of the rule of each single-valued field, then cut at `limit`. The line of the selected
    value of each single-valued field is never cut.
    """
    ordered = by_precedence(lines, supports)
    seen: set[SingleValuedField] = set()
    selected: set[int] = set()
    for place, line in enumerate(ordered):
        field = line.stated[0].field if line.stated else None
        if field is not None and field not in seen:
            seen.add(field)
            selected.add(place)
    kept = [line for place, line in enumerate(ordered) if place < limit or place in selected]
    if len(kept) == len(ordered):
        return kept
    return [*kept, Line(text=f"({len(ordered) - len(kept)} more lines cut. {narrow})", stated=())]


def cited_passages(support: Support) -> list[CitedPassage]:
    """The passages that a support cites, those of the claims that an inference rests on included."""
    match support.evidence:
        case CitedPassage() as passage:
            return [passage]
        case CitedReport():
            return []
        case CitedInference(rests_on=rests_on):
            return [passage for basis in rests_on if isinstance(basis, Support) for passage in cited_passages(basis)]
        case _:
            assert_never(support.evidence)


def rendered(lines: Sequence[Line], supports: Mapping[ClaimId, Support]) -> str:
    """
    Each fact, then the support of each of its claims, separated by semicolons: `id state`, the detail, the
    citation with the kind of the source and the quote, or the reporter and their words, or the method and the
    reason of an inference with each claim that it rests on, the speaker of a transcript passage with their role
    and authority, and each verdict with who gave it and its method or reason.
    A state that a person's verdict decided is followed by `by person` and the person's name. An unverified state
    is followed by its producer, so that a claim of a verifier stands apart from one of an extractor. The first
    citation of a document gives its revision and later ones leave it out, unless the result cites the document at
    two revisions.
    """
    revisions: defaultdict[str, set[str]] = defaultdict(set)
    for line in lines:
        for stated in line.stated:
            for passage in cited_passages(supports[stated.found.claim.id]):
                revisions[passage.source].add(passage.revision)
    shown: set[str] = set()

    def cited(support: Support) -> str:
        match support.evidence:
            case CitedPassage() as passage:
                if passage.source in shown and len(revisions[passage.source]) == 1:
                    place = f"{passage.source}#L{passage.first_line}-L{passage.last_line}"
                else:
                    shown.add(passage.source)
                    place = cite(support.claim)
                quoted = f'{place} ({passage.kind.value}) "{one_line(passage.quote)}"'
                return quoted if passage.speaker is None else f"{quoted}, said by {spoken(passage.speaker)}"
            case CitedReport(origin=origin, content=content):
                return f'reported by {one_line(origin)}: "{one_line(content)}"'
            case CitedInference(method=method, reason=reason, rests_on=rests_on):
                bases = " and ".join(f"({basis_text(basis)})" for basis in rests_on)
                return f'inferred by {method.value}: "{one_line(reason)}", resting on {bases}'
            case _:
                assert_never(support.evidence)

    def basis_text(basis: Support | UnreadBasis) -> str:
        """A claim that an inference rests on: its id, its state and its citation. A deeper inference cites ids."""
        match basis:
            case Support(evidence=CitedInference()):
                return f"{basis.claim.id} {state_text(basis)}, {cite(basis.claim)}"
            case Support():
                return f"{basis.claim.id} {state_text(basis)}, {cited(basis)}"
            case UnreadBasis(claim=claim):
                return f"{claim} not read by this version"
            case _:
                assert_never(basis)

    def spoken(speaker: Speaker) -> str:
        name = speaker.person if speaker.name is None else speaker.name
        known = [] if speaker.role is None else [speaker.role]
        return f"{name} ({', '.join([*known, speaker.authority])})"

    def judged(verdict: Upheld | Rejected) -> str:
        by = f"{verdict.producer.kind} {verdict.producer.name}"
        match verdict:
            case Upheld(method=method):
                return f"upheld by {by} ({method})"
            case Rejected(reason=reason):
                return f"rejected by {by} ({reason})"
            case _:
                assert_never(verdict)

    def state_text(support: Support) -> str:
        person = support.decided_by
        if person is not None:
            return f"{support.state} by person {person}"
        match support.state:
            case State.unverified:
                producer = support.claim.producer
                return f"{support.state} by {producer.kind} {producer.name}"
            case State.upheld | State.rejected | State.contested | State.stale:
                return support.state
            case _:
                assert_never(support.state)

    def claims(stated: tuple[Stated, ...]) -> str:
        return "; ".join(
            ", ".join(
                [
                    f"{item.found.claim.id} {state_text(supports[item.found.claim.id])}",
                    *([item.detail] if item.detail else []),
                    cited(supports[item.found.claim.id]),
                    *(judged(verdict) for verdict in supports[item.found.claim.id].verdicts),
                    *(
                        f"a verdict not recognized by this version: {one_line(verdict.record)}"
                        for verdict in supports[item.found.claim.id].unrecognized_verdicts
                    ),
                ]
            )
            for item in stated
        )

    return "\n".join(line.text if not line.stated else f"{line.text} | {claims(line.stated)}" for line in lines)


def answer(index: Connection, lines: Sequence[Line]) -> ToolResult:
    """The rendered lines with the support of each claim, the values of a single-valued field in precedence."""
    supports = read_supports(index, (stated.found for line in lines for stated in line.stated))
    return ToolResult(content=rendered(by_precedence(lines, supports), supports))


def claims_about_group(index: Connection, group: Sequence[str]) -> list[Found]:
    """Every claim about the elements of one group of merges, each once, in the order the atlas recorded them."""
    held = {found.claim.id: found for key in group for found in claims_about(index, key)}
    return sorted(held.values(), key=lambda found: (found.claim.recorded, found.claim.id))


def merge_support_lines(index: Connection, key: str, merges: Merges) -> list[Line]:
    """The same-as claims that join the group of the key, each with its support."""
    joining = claims_with_ids(index, merges.joined_by.get(merges.kept(key), ()))
    return facts(("  ", found) for _, found in sorted(joining.items()))


def merge_lines(index: Connection, key: str, merges: Merges) -> list[Line]:
    """
    A key of a merged element answers for its kept element and says so. A kept element names the elements merged
    into it. The same-as claims that join the group follow, with their support.
    """
    group = merges.group(key)
    kept, merged = group[0], group[1:]
    return [
        *plain([f"{key} is merged into {kept}: the lines below are about {kept}"] if key != kept else []),
        *plain([f"merged into {kept}: {', '.join(merged)}"] if merged else []),
        *merge_support_lines(index, key, merges),
    ]


def as_kept(found: Iterable[Found], merges: Merges) -> list[Found]:
    """
    The claims as they read for the kept elements, without the same-as claims that join a group: `merge_lines` shows
    those. Equal facts of one group then give one line.
    """
    joined = {claim for claims in merges.joined_by.values() for claim in claims}
    return [
        replace(item, claim=item.claim.model_copy(update={"statement": kept_statement(item.claim.statement, merges)}))
        for item in found
        if item.claim.id not in joined
    ]


def live_claims_about(index: Connection, key: str) -> list[Found]:
    """The claims about a thing that are neither rejected nor stale."""
    return [found for found in claims_about(index, key) if found.state.in_force]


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
        case (
            SystemRef()
            | CodebaseRef()
            | PartRef()
            | NamespaceRef()
            | DatasetRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | OpenRef()
        ):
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


def trace(start: Ref, derivations: list[tuple[Found, Derivation]], direction: Direction, merges: Merges) -> list[Step]:
    """
    Order the derivations of a trace by their distance from the start, nearest first, so that each step
    starts where an earlier step ended. An element and the elements merged into it are one end of a step.
    """

    def continues(derivation: Derivation, reached: Ref) -> bool:
        match direction:
            case Direction.upstream:
                ends = {merges.kept(key) for key in with_container(reached)}
                return merges.kept(key_of(derivation.target)) in ends
            case Direction.downstream:
                ends = {merges.kept(key) for key in with_container(derivation.source)}
                return merges.kept(key_of(reached)) in ends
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
            | Declaration()
            | Name()
            | Description()
            | Derivation()
            | Access()
            | Meaning()
            | ConceptRelation()
            | ConceptGlossary()
            | ConceptCategory()
            | Abbreviation()
            | Usage()
            | KindOfSystem()
            | Owner()
            | PersonRole()
            | Authority()
            | PrimaryKey()
            | ForeignKey()
            | DatasetIndex()
            | ClassificationAssignment()
            | Relationship()
            | RuleScope()
            | Formula()
            | OpenFieldValue()
            | OpenRelation()
            | SameAs()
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
                Declaration()
                | Name()
                | Description()
                | Derivation()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | ConceptCategory()
                | Abbreviation()
                | Usage()
                | KindOfSystem()
                | Owner()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Relationship()
                | RuleScope()
                | Formula()
                | Gap()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                pass
            case _:
                assert_never(item.claim.statement)
    return processes


def trace_gaps(
    index: Connection, steps: list[Step], reached: list[Ref], direction: Direction, merges: Merges
) -> list[Found]:
    """
    The gaps in force where the trace stops: on each thing it reached or the dataset of such a field, on each
    process of its steps, and on each process that writes what it reached (upstream) or reads it (downstream). A
    thing stands for each element of its group of merges.
    """
    match direction:
        case Direction.upstream:
            mode = AccessMode.write
        case Direction.downstream:
            mode = AccessMode.read
        case _:
            assert_never(direction)
    assets = {member for ref in reached for key in with_container(ref) for member in merges.group(key)}
    accessing = processes_with_access(
        (found for key in sorted(assets) for found in live_claims_about(index, key)), assets, mode
    )
    processes = [*(step.by for step in steps if step.by is not None), *accessing]
    keys = dict.fromkeys(
        [
            *(member for ref in reached for key in sorted(with_container(ref)) for member in merges.group(key)),
            *(member for process in processes for member in merges.group(key_of(process))),
        ]
    )
    held = {
        found.claim.id: found
        for key in keys
        for found in live_claims_about(index, key)
        if stops_trace(found.claim.statement)
    }
    return list(held.values())


def derivations_reached(index: Connection, group: Sequence[str], direction: Direction, merges: Merges) -> list[Found]:
    """
    The derivations in force that a walk from the group reaches. The walk goes on from each element merged into a
    thing that it reaches, and from the kept element of each merged element that it reaches.
    """
    match direction:
        case Direction.upstream:
            walk = upstream_of
        case Direction.downstream:
            walk = downstream_of
        case _:
            assert_never(direction)
    keys = set(group)
    while True:
        found = walk(index, sorted(keys))
        more = {
            member
            for _, derivation in as_derivations(found)
            for ref in (derivation.target, derivation.source)
            for key in with_container(ref)
            if merges.kept(key) in merges.joined_by
            for member in merges.group(key)
        } - keys
        if not more:
            return found
        keys |= more


def trace_lines(index: Connection, key: str, direction: Direction, settings: AtlasSettings) -> ToolResult:
    merges = read_merges(index)
    group = merges.group(key)
    start = declared_ref(index, group[0])
    if start is None:
        return unknown_key(key)
    derivations = as_derivations(derivations_reached(index, group, direction, merges))
    steps = trace(start, derivations, direction, merges)
    reached = [start, *(step.reaches for step in steps)]
    step_lines = facts((f"step {step.hop}: ", step.found) for step in steps)
    gap_lines = facts(("gap: ", gap) for gap in trace_gaps(index, steps, reached, direction, merges))
    cycle_lines = plain(
        f"derivations form a cycle through: {', '.join(group)}"
        for group in cycles_of((key_of(derivation.source), key_of(derivation.target)) for _, derivation in derivations)
    )
    stop_lines = plain(stop_texts(index, start, direction, merges))
    if not step_lines and not gap_lines and not stop_lines:
        return ToolResult(content=f"The atlas holds no {direction} derivation and no gap for {key}.")
    return answer(
        index,
        [
            *merge_lines(index, key, merges),
            *bounded(
                step_lines,
                settings.listed_steps,
                f"Call atlas_{direction} with a thing from the last step shown to follow the trace further.",
            ),
            *bounded(gap_lines, settings.listed_gaps, "Call atlas_about with a thing of the trace to see its gaps."),
            *cycle_lines,
            *stop_lines,
        ],
    )


def stop_texts(index: Connection, start: Ref, direction: Direction, merges: Merges) -> list[str]:
    """
    Upstream, for a dataset: where the upstream trace of its group of merges stops, as an infer task gives it, each
    stop named by the kept key of its group. None downstream or for another kind.
    """
    match direction:
        case Direction.upstream:
            pass
        case Direction.downstream:
            return []
        case _:
            assert_never(direction)
    match start:
        case DatasetRef():
            stops = upstream_trace_stops(index, key_of(start), frozenset(), merges)
            return [f"upstream trace stops at: {stops_text(stops, frozenset())}"] if stops else []
        case (
            SystemRef()
            | CodebaseRef()
            | PartRef()
            | NamespaceRef()
            | FieldRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | OpenRef()
        ):
            return []
        case _:
            assert_never(start)


@dataclass(frozen=True)
class ConceptClaims:
    """Meanings in match order."""

    declarations: tuple[Found, ...]
    details: tuple[Found, ...]
    """Names, descriptions, abbreviations and usages."""
    glossaries: tuple[Found, ...]
    categories: tuple[Found, ...]
    relations: tuple[tuple[Found, ConceptRelation], ...]
    formulas: tuple[tuple[Found, Formula], ...]
    meanings: tuple[tuple[Found, Meaning], ...]


def group_concept_claims(found: Iterable[Found]) -> ConceptClaims:
    declarations: list[Found] = []
    details: list[Found] = []
    glossaries: list[Found] = []
    categories: list[Found] = []
    relations: list[tuple[Found, ConceptRelation]] = []
    formulas: list[tuple[Found, Formula]] = []
    meanings: list[tuple[Found, Meaning]] = []
    for item in found:
        match item.claim.statement:
            case Declaration():
                declarations.append(item)
            case (
                Name()
                | Description()
                | Abbreviation()
                | Usage()
                | ClassificationAssignment()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                details.append(item)
            case ConceptGlossary():
                glossaries.append(item)
            case ConceptCategory():
                categories.append(item)
            case ConceptRelation() as relation:
                relations.append((item, relation))
            case Formula() as formula:
                formulas.append((item, formula))
            case Meaning() as meaning:
                meanings.append((item, meaning))
            case (
                Derivation()
                | Access()
                | Relationship()
                | RuleScope()
                | Gap()
                | KindOfSystem()
                | Owner()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
            ):
                pass
            case _:
                assert_never(item.claim.statement)
    order = list(Match)
    return ConceptClaims(
        declarations=tuple(declarations),
        details=tuple(details),
        glossaries=tuple(glossaries),
        categories=tuple(categories),
        relations=tuple(relations),
        formulas=tuple(formulas),
        meanings=tuple(sorted(meanings, key=lambda pair: order.index(pair[1].match))),
    )


def default_glossary_lines(index: Connection, key: str, glossaries: Iterable[Found], indent: str) -> list[Line]:
    """
    For a concept without a glossary statement in force among `glossaries`, its concept glossary claims, the default
    glossary of the project of each of its declarations in force. Nothing for a thing of another kind.
    """
    if any(item.state.in_force for item in glossaries):
        return []
    homes = sorted(read_home_glossaries(index, [key]).get(key, frozenset()))
    return plain(f"{indent}{key} is in {glossary}, the default glossary of its project" for glossary in homes)


def build_glossary_lines(index: Connection, key: str, claims: ConceptClaims) -> list[Line]:
    """The glossary of the concept, then its categories."""
    return [
        *facts(("  ", found) for found in claims.glossaries),
        *default_glossary_lines(index, key, claims.glossaries, "  "),
        *facts(("  ", found) for found in claims.categories),
    ]


def find_dataset(asset: DatasetRef | FieldRef) -> str:
    match asset:
        case FieldRef():
            return key_of(asset.container)
        case DatasetRef():
            return key_of(asset)
        case _:
            assert_never(asset)


def build_part(header: str, lines: Sequence[Line]) -> list[Line]:
    return [*plain([header]), *lines] if lines else []


def build_relation_lines(index: Connection, key: str, relations: Sequence[tuple[Found, ConceptRelation]]) -> list[Line]:
    """With count of assets storing a narrower concept."""
    narrower = [
        key_of(relation.subject)
        for _, relation in relations
        if relation.relation is ConceptRelationKind.parent_concept and key_of(relation.other) == key
    ]
    counts = count_assets(index, narrower)

    def describe_relation(relation: ConceptRelation) -> str:
        subject = key_of(relation.subject)
        stored = f" ({counts.get(subject, 0)} assets store {subject})" if subject in narrower else ""
        return f"  {describe(relation)}{stored}"

    return group_lines(
        (describe_relation(relation), Stated(found=found, detail="", field=sole_field(relation)))
        for found, relation in relations
    )


def describe_meaning(meaning: Meaning, data_types: Mapping[str, tuple[str, ...]]) -> str:
    asset = key_of(meaning.asset)
    where = "" if meaning.restriction is None else f" where {one_line(meaning.restriction)}"
    return f"  {meaning.match} {labelled(asset, data_types.get(asset, ()), (), ())}{where}"


def find_rule_declarations(found: Iterable[Found]) -> list[tuple[Found, str | None]]:
    declared: list[tuple[Found, str | None]] = []
    for item in found:
        match item.claim.statement:
            case RuleDeclaration(expression=expression):
                declared.append((item, expression))
            case (
                Declaration()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | ConceptCategory()
                | Abbreviation()
                | Usage()
                | KindOfSystem()
                | Owner()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Relationship()
                | RuleScope()
                | Formula()
                | Gap()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                pass
            case _:
                assert_never(item.claim.statement)
    return declared


def build_required_rule_lines(index: Connection, datasets: Sequence[str]) -> tuple[list[Line], int]:
    """With count of rules that hold."""
    lines: list[Line] = []
    holding = 0
    for dataset in datasets:
        for in_force in rules_in_force(index, dataset):
            match in_force.status:
                case RuleStatus.holds:
                    holding += 1
                case RuleStatus.required:
                    declared = find_rule_declarations(live_claims_about(index, in_force.rule))
                    lines.extend(
                        group_lines(
                            (
                                f"  {dataset} requires {in_force.rule}{bracketed(expression)}",
                                Stated(found=found, detail="", field=sole_field(found.claim.statement)),
                            )
                            for found, expression in declared
                        )
                        or plain([f"  {dataset} requires {in_force.rule} (no declaration in force)"])
                    )
                case _:
                    assert_never(in_force.status)
    return lines, holding


def describe_join(relationship: Relationship) -> str:
    """Many side first."""
    match relationship.cardinality:
        case Cardinality.one_to_many:
            flipped = Relationship(
                kind="relationship",
                left=relationship.right,
                right=relationship.left,
                cardinality=Cardinality.many_to_one,
            )
            return describe(flipped)
        case Cardinality.one_to_one | Cardinality.many_to_one | Cardinality.many_to_many:
            return describe(relationship)
        case _:
            assert_never(relationship.cardinality)


def join_lines(prefix: str, found: Iterable[Found]) -> list[Line]:
    """
    One line per set of paired fields, in the order of the first claim, with each relationship and foreign key claim
    that pairs them. A foreign key is a many-to-one join from its fields to the fields that it refers to. Its claim
    is marked as a foreign key with its constraint name. The line shows the join of its first claim. A join that a
    source writes comes before an inferred one.
    """
    lines: dict[frozenset[tuple[str, ...]], tuple[str, list[Stated]]] = {}
    for item in written_first(found, lambda item: item):
        match item.claim.statement:
            case Relationship() as relationship:
                joined, detail = relationship, ""
            case ForeignKey(fields=fields, references=references, name=name):
                joined = Relationship(
                    kind="relationship", left=fields, right=references, cardinality=Cardinality.many_to_one
                )
                detail = "foreign key" if name is None else f"foreign key {name!r}"
            case other:
                raise TypeError(f"expected a relationship or a foreign key, got {other.kind}")
        pairs = frozenset(
            tuple(sorted((key_of(left), key_of(right)))) for left, right in zip(joined.left, joined.right, strict=True)
        )
        lines.setdefault(pairs, (f"{prefix}{describe_join(joined)}", []))[1].append(
            Stated(found=item, detail=detail, field=sole_field(item.claim.statement))
        )
    return [Line(text=text, stated=tuple(stated)) for text, stated in lines.values()]


def facts_and_joins(found: Iterable[Found]) -> tuple[list[Found], list[Found]]:
    """
    The claims that show as facts, and the claims that show as joins. A relationship shows as a join only. A foreign
    key shows as a fact, and also as a join while it is in force.
    """
    shown: list[Found] = []
    joins: list[Found] = []
    for item in found:
        match item.claim.statement:
            case Relationship():
                joins.append(item)
            case ForeignKey():
                shown.append(item)
                if item.state.in_force:
                    joins.append(item)
            case (
                Declaration()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | ConceptCategory()
                | Abbreviation()
                | Usage()
                | KindOfSystem()
                | Owner()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | RuleScope()
                | Formula()
                | Gap()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                shown.append(item)
            case _:
                assert_never(item.claim.statement)
    return shown, joins


def build_join_lines(index: Connection, datasets: Sequence[str]) -> list[Line]:
    return join_lines("  ", (found for found in read_joins_between(index, datasets) if found.state.in_force))


def build_concept_lines(index: Connection, merges: Merges, asked: str, settings: AtlasSettings) -> list[Line]:
    """
    The parts of a concept, from the claims about the concept and about each concept merged into it, as they read
    for the kept elements: a dataset and a dataset merged into it are stored in once.
    """
    group = merges.group(asked)
    key = group[0]
    about = claims_about_group(index, group)
    claims = group_concept_claims(as_kept((found for found in about if found.state is not State.rejected), merges))
    rejected = sum(found.state is State.rejected for found in about)
    narrow = (
        "Select from the meaning table with atlas_query where concept = :concept, "
        f"with parameters {json.dumps({'concept': key})}."
    )
    data_types = read_field_data_types(index, (key_of(meaning.asset) for _, meaning in claims.meanings))
    stored = [(describe_meaning(meaning, data_types), found, meaning) for found, meaning in claims.meanings]
    stored_lines = group_lines(
        (text, Stated(found=found, detail="", field=sole_field(meaning))) for text, found, meaning in stored
    )
    shown = {line.text for line in stored_lines[: settings.listed_assets]}
    # A field input is in its dataset. An open element input, such as the parameter of a routine, is in none.
    input_datasets: list[str] = []
    for _, formula in claims.formulas:
        for ref in formula.inputs:
            match ref:
                case FieldRef():
                    input_datasets.append(key_of(ref.container))
                case OpenRef():
                    pass
                case _:
                    assert_never(ref)
    datasets = list(
        dict.fromkeys(
            [
                *input_datasets,
                *(find_dataset(meaning.asset) for text, _, meaning in stored if text in shown),
            ]
        )
    )
    rules, holding = build_required_rule_lines(index, datasets)
    gaps = [found for found in read_meaning_gaps(index, datasets) if found.state.in_force]
    defined = any(
        isinstance(found.claim.statement, ConceptDeclaration) and found.claim.statement.definition is not None
        for found in claims.declarations
    )
    not_known = [
        *plain([] if defined else ["  no definition"]),
        *plain(["  no field or dataset stores this concept"] if not claims.meanings else []),
        *plain(["  no formula"] if not claims.formulas else []),
        *facts(("  ", found) for found in gaps),
    ]
    return [
        *build_part("definition:", facts(("  ", found) for found in [*claims.declarations, *claims.details])),
        *build_part("glossary:", build_glossary_lines(index, key, claims)),
        *build_part("relations:", build_relation_lines(index, key, claims.relations)),
        *build_part("formula:", facts(("  ", found) for found, _ in claims.formulas)),
        *build_part("stored in:", bounded(stored_lines, settings.listed_assets, narrow)),
        *build_part(
            "rules:",
            [
                *bounded(rules, settings.listed_facts, narrow),
                *plain([f"  ({holding} rules that hold left out)"] if holding else []),
            ],
        ),
        *build_part("joins:", bounded(build_join_lines(index, datasets), settings.listed_facts, narrow)),
        *build_part("not known:", not_known),
        *plain([f"({rejected} rejected claims left out)"] if rejected else []),
    ]


def empty_atlas_refusal(reader: Engine) -> ToolResult | None:
    with reader.connect() as index:
        claims = sum(claim_counts(index).values())
    return None if claims else ToolResult(content="The atlas has no claims. Build it first.", is_error=True)


def look_up(reader: Engine, read: Callable[[Connection], ToolResult]) -> ToolResult:
    """Snapshot read."""
    if refusal := empty_atlas_refusal(reader):
        return refusal
    with reader.begin() as index:
        return read(index)


@plain_tool
def atlas_locate(
    working_dir: Annotated[AbsolutePath, Field(description="Absolute path of your working directory.")],
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Find the project that holds your working directory, and add it when it is new. Returns the project id, to pass
    as project to every atlas tool.
    """
    located = project_of(working_dir)
    with writer.begin() as connection:
        add_project(connection, located, datetime.now(UTC))
    return ToolResult(content=located.id)


def build_find_lines(index: Connection, found: FoundKeys, text: str, limit: int) -> list[Line]:
    """
    A key of a merged element shows as its kept element, once, with the key that matched and the same-as claims that
    join its group, each with its support.
    """
    merges = read_merges(index)
    ordered: dict[str, tuple[str, bool]] = {}
    for key, by_meaning in find_order(found):
        ordered.setdefault(merges.kept(key), (key, by_meaning))
    shown = list(ordered.items())[:limit]
    about = read_statements_about(index, [key for _, (key, _) in shown])

    def reason(kept: str, key: str, *, by_meaning: bool) -> str:
        explained = explain_match(key, about.get(key, ()), text, by_meaning=by_meaning)
        return explained if key == kept else f"{key} is merged into it: {explained}"

    return [
        *(
            line
            for kept, (key, by_meaning) in shown
            for line in [
                *plain([f"{kept} | {reason(kept, key, by_meaning=by_meaning)}"]),
                *(merge_support_lines(index, key, merges) if key != kept else []),
            ]
        ),
        *plain(
            [f"({len(ordered) - limit} more keys cut. Give more words, or a kind.)"] if len(ordered) > limit else []
        ),
    ]


def keep_inside(reader: Engine, found: FoundKeys, within: str) -> FoundKeys:
    with reader.begin() as connection:
        inside = things_inside(connection, within)
    return replace(
        found,
        substring=tuple(key for key in found.substring if key in inside),
        meaning=tuple(key for key in found.meaning if key in inside),
    )


@plain_tool
async def atlas_find(
    text: Annotated[
        str,
        Field(
            min_length=1,
            description="Words or a phrase from the question, such as a name or what the data means: "
            "'customer email' or 'customers who left'. Letter case is ignored, and a space, '_' and '-' match each "
            "other.",
        ),
    ],
    kind: Annotated[
        str | None,
        Field(
            min_length=1,
            description="Only things of this kind: system, codebase, namespace, dataset, field, process, concept, "
            "rule, glossary, category or classification, or the kind name of an open element.",
        ),
    ] = None,
    within: Annotated[
        ThingKey | None,
        Field(
            description="Only things inside the thing with this key, at any depth: a system includes the systems "
            "that are part of it, a namespace includes the namespaces and datasets below it, and a thing includes "
            "the open elements that it holds and the open elements that they hold."
        ),
    ] = None,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """Find keys for words of a question. Name and description matches first, then meaning matches, concepts first. Returns `key | reason` per line. Check a meaning match with atlas_concept or atlas_about."""
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := await asyncio.to_thread(empty_atlas_refusal, reader):
        return refusal
    kinds = [] if kind is None else [search_kind(kind)]
    found = await find_keys(reader, index, text, kinds, settings.atlas.listed_matches)
    if within is not None:
        found = await asyncio.to_thread(keep_inside, reader, found, within)

    def read() -> tuple[list[Line], dict[ClaimId, Support]]:
        with reader.begin() as connection:
            lines = build_find_lines(connection, found, text, settings.atlas.listed_matches)
            return lines, read_supports(connection, (stated.found for line in lines for stated in line.stated))

    lines, supports = await asyncio.to_thread(read)
    match found:
        case FoundKeys(behind=True):
            note = ["The search index is behind while a build runs: meaning matches can miss what the build added."]
        case FoundKeys(available=False):
            note = [
                "Search by meaning was not available: only names and descriptions that hold the text were searched."
            ]
        case _:
            note = []
    unavailable = plain(note)
    if not lines:
        return ToolResult(
            content="\n".join(
                [
                    f"No thing has a name that holds {text!r}. Try a shorter part or another name.",
                    *(line.text for line in unavailable),
                ]
            )
        )
    return ToolResult(content=rendered([*lines, *unavailable], supports))


@plain_tool
def atlas_about(
    key: ThingKey,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    List every claim about the thing with this key that is not rejected: declaration, names, descriptions, meanings,
    accesses, derivations, rule scopes, gaps, owners and classifications, for a concept its glossary, categories,
    abbreviations, usages and relations, for a system its kind, and for a dataset the joins of its fields, its
    primary key, its indexes and the foreign keys from it and to it; each foreign key in force also shows as a
    many-to-one join. Returns one line per fact, `fact | claim state,
    citation`, with the claims that state the same fact separated by semicolons, for a concept without a glossary
    statement a line with its default glossary, then `contains:` and one line per contained thing, such as the
    categories of a glossary, each field of a dataset with its data type, or each dataset and process of a system,
    then the count of rejected claims left out, then each claim that this version does not recognize, with its kind,
    state and stored record. A state that a person decided names the
    person, and an unverified state names its producer. A document's revision is given at its first citation only.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal

    def read(index: Connection) -> ToolResult:
        merges = read_merges(index)
        group = merges.group(key)
        own = claims_about_group(index, group)
        unrecognized = list(
            {claim.id: claim for member in group for claim in unrecognized_about(index, member)}.values()
        )
        if not own and not unrecognized:
            return unknown_key(key)
        own_ids = {item.claim.id for item in own}
        of_fields = {
            item.claim.id: item
            for member in group
            for item in joins_and_keys_of_fields(index, member)
            if item.claim.id not in own_ids
        }
        about = [*own, *of_fields.values()]
        found = [item for item in about if item.state is not State.rejected]
        rejected = len(about) - len(found)
        shown, joins = facts_and_joins(as_kept(found, merges))
        contained = list(
            {
                merges.kept(thing.key): labelled(merges.kept(thing.key), thing.data_types, (), ())
                for member in group
                for thing in contents_of(index, member)
            }.values()
        )
        contained_lines = [
            *plain(["contains:"] if contained else []),
            *bounded(
                plain(f"  {text}" for text in contained),
                settings.atlas.listed_contents,
                "Select from the thing table with atlas_query where container = :container and a filter on name, "
                f"with parameters {json.dumps({'container': key})}.",
            ),
        ]
        fact_lines = [*facts(("", item) for item in shown), *join_lines("", joins)]
        return answer(
            index,
            [
                *merge_lines(index, key, merges),
                *bounded_in_order(
                    fact_lines,
                    read_supports(index, (stated.found for line in fact_lines for stated in line.stated)),
                    settings.atlas.listed_facts,
                    "Select from the claim and mention tables with atlas_query to filter by kind, "
                    "with the key and the kind in parameters.",
                ),
                *default_glossary_lines(index, group[0], group_concept_claims(found).glossaries, ""),
                *contained_lines,
                *plain([f"({rejected} rejected claims left out)"] if rejected else []),
                *plain(["not recognized by this version:"] if unrecognized else []),
                *plain(
                    f"  {claim.kind} | {claim.id} {claim.state or 'no state'}: {one_line(claim.record)}"
                    for claim in unrecognized
                ),
            ],
        )

    return look_up(reader, read)


@plain_tool
def atlas_upstream(
    key: ThingKey,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    Trace where the data of a dataset or field key comes from; a field also follows the derivations of its dataset.
    Returns one line per derivation, `step N: target <- source (transformation) | claim state, by process
    [expression], citation`, nearest step first, with the claims that state it separated by semicolons, then each gap
    where the trace stops, on a thing it reached or on a process that does a step or writes what it reached, then
    one line for each cycle that the derivations of the trace form, with the keys of its things. For a dataset, a
    last line names the datasets where its upstream trace stops, as an infer task lists them: each
    dataset that the trace reaches and that is not fed. A dataset is fed when a dataset-level derivation in force
    gives its data, or when derivations in force give the data of some of its fields and of each of its declared
    fields. A stop lists the declared fields that no derivation gives when derivations give some of them. The trace
    reaches the fields of each dataset that it reaches, the dataset of each field, and the source of each
    derivation of what it reaches.
    A state that a person decided names the person. A document's revision is given at its first citation only.
    identity is an unchanged copy or a rename, transformation and aggregation compute the value, and the other
    transformations only decide which rows or values pass.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    return look_up(reader, lambda index: trace_lines(index, key, Direction.upstream, settings.atlas))


@plain_tool
def atlas_downstream(
    key: ThingKey,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    Trace what is derived from a dataset or field key; a dataset includes its fields.
    Returns one line per derivation, `step N: target <- source (transformation) | claim state, by process
    [expression], citation`, nearest step first, with the claims that state it separated by semicolons, then each gap
    on a thing it reaches or on a process that does a step or reads what it reaches, then one line for each cycle
    that the derivations of the trace form, with the keys of its things. A state that a person decided names the
    person. A document's revision is given at its first citation only. identity is an unchanged copy or a rename,
    transformation and aggregation compute the value, and the other transformations only decide which rows or values
    pass.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    return look_up(reader, lambda index: trace_lines(index, key, Direction.downstream, settings.atlas))


@plain_tool
def atlas_rules(
    key: ThingKey,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    List the rules in force for the thing with this key, from its own scopes, its containers and the things its data
    comes from. Returns per rule a line with its status (required: a query must apply it; holds: the data already
    satisfies it), then the declaration with its expression, then the nearest scopes that decide, each as
    `fact | claim state, citation`. A state that a person decided names the person. A document's revision is given
    at its first citation only.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal

    def read(index: Connection) -> ToolResult:
        merges = read_merges(index)
        group = merges.group(key)
        if declared_ref(index, group[0]) is None:
            return unknown_key(key)
        reaching: dict[str, RuleInForce] = {}
        for member in group:
            for found in rules_in_force(index, member):
                held = reaching.setdefault(found.rule, found)
                if held.status is RuleStatus.holds and found.status is RuleStatus.required:
                    reaching[found.rule] = found
        lines: list[Line] = [*merge_lines(index, key, merges)]
        for in_force in reaching.values():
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
        if not reaching:
            return ToolResult(content=f"No rule reaches {key}.")
        return answer(
            index, bounded(lines, settings.atlas.listed_facts, "Ask for a field or a dataset instead of a system.")
        )

    return look_up(reader, read)


@plain_tool
def atlas_concept(
    key: ThingKey,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """Gather what a query about one concept key needs, such as concept:churn. Returns parts: definition (with names, descriptions, abbreviations and usages), glossary (with categories), relations, formula, stored in, rules, joins (with each foreign key in force as a join), not known. Each line is `fact | claim state, citation`. Claims in force only."""
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal

    def read(index: Connection) -> ToolResult:
        merges = read_merges(index)
        group = merges.group(key)
        declared = declared_ref(index, group[0])
        match declared:
            case None:
                return unknown_key(key)
            case ConceptRef():
                return answer(
                    index, [*merge_lines(index, key, merges), *build_concept_lines(index, merges, key, settings.atlas)]
                )
            case (
                SystemRef()
                | CodebaseRef()
                | PartRef()
                | NamespaceRef()
                | DatasetRef()
                | FieldRef()
                | ProcessRef()
                | RuleRef()
                | GlossaryRef()
                | CategoryRef()
                | ClassificationRef()
                | PersonRef()
                | OpenRef()
            ):
                return ToolResult(content=f"{key} is not a concept. Call atlas_about with it.", is_error=True)
            case _:
                assert_never(declared)

    return look_up(reader, read)


class ConceptProposal(BaseModel):
    name: Annotated[str, Field(min_length=1, description="The proposed concept name, such as 'churned customer'.")]
    definition: Annotated[
        str | None,
        Field(min_length=1, description="A few words on what it means. Leave out when the user gave no definition."),
    ] = None


def build_concept_match_lines(matches: ConceptMatches) -> list[str]:
    def heading(proposal: Proposal) -> str:
        definition = f": {one_line(proposal.definition)}" if proposal.definition else ""
        return f"{proposal.key or proposal.name}{definition}"

    shown = [found for found in matches.found if found.candidates or found.proposal.key is None]
    lines = [
        line
        for found in shown
        for line in (
            heading(found.proposal),
            *(
                f"  {candidate.key} | {one_line(candidate.definition) or 'no definition'} | {candidate.reason}"
                for candidate in found.candidates
            ),
            *(["  no match"] if not found.candidates else []),
        )
    ]
    if not lines:
        lines = ["No two declared concepts look alike."]
    elif any(found.candidates for found in shown):
        lines.append(
            "Judge each pair as same, narrower, broader, related, attribute or distinct. "
            "The matcher records the pairs of declared concepts with atlas_submit_matches."
        )
    if not matches.by_meaning:
        lines.append("Search by meaning was not available: only names were compared.")
    return lines


@plain_tool
async def atlas_concept_matches(
    proposals: Annotated[
        list[ConceptProposal] | None,
        Field(
            description="Proposed concepts to compare with the declared ones. Leave out to compare each declared "
            "concept with the others."
        ),
    ] = None,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Find declared concepts that may be the same as, or close to, a proposed concept under another name, by name
    words and by meaning. Lists at most a few candidates for each proposal: `key | definition | reason`. Pairs that
    a concept relation already links are left out. Writes nothing.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := await asyncio.to_thread(empty_atlas_refusal, reader):
        return refusal
    wanted = (
        None
        if proposals is None
        else [Proposal(name=proposal.name, definition=proposal.definition) for proposal in proposals]
    )
    matches = await find_concept_matches(reader, index, wanted, settings.atlas.listed_concept_matches)
    return ToolResult(content="\n".join(build_concept_match_lines(matches)))


@plain_tool
def atlas_query(
    sql: Annotated[
        str,
        Field(
            description="One select statement in SQLite on the tables that atlas_schema lists, with no quoted text. "
            "Name each value, such as a key, a state or a name pattern, as :name, as in `where key = :key`."
        ),
    ],
    parameters: QueryParameters,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    Run one select statement on the atlas index, with each value in parameters. Returns a header line and one line
    per row, with values separated by ' | '. A statement that runs too long is stopped.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := empty_atlas_refusal(reader):
        return refusal
    bound = settings.atlas.query_time
    try:
        with reader.connect() as connection, time_bound(connection, bound):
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
def atlas_schema(project: AnyProjectId = None, reader: Engine = GetReaderDep) -> ToolResult:
    """
    List the tables of the atlas index with their columns, for atlas_query. Returns one line per table, followed by
    indented lines with the comments of the table and of its columns.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := empty_atlas_refusal(reader):
        return refusal
    note = (
        "Tables other than project, document, claim, mention, reading, kept and verdict hold only claims that "
        "are neither rejected nor stale. Join claim on claim.id = <table>.claim for the state and the citation."
    )
    return ToolResult(content="\n".join([*schema_lines(index_tables()), note]))


ATLAS_LOOKUP_TOOLS: list[Tool] = [
    atlas_locate,
    atlas_find,
    atlas_about,
    atlas_upstream,
    atlas_downstream,
    atlas_rules,
    atlas_concept,
    atlas_concept_matches,
    atlas_query,
    atlas_schema,
]
