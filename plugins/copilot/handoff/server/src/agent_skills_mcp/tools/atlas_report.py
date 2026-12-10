from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, assert_never

from fastmcp.tools import Tool, ToolResult
from pydantic import Field
from sqlalchemy import Engine

from agent_skills_mcp.atlas.apache.gaps import GapReport
from agent_skills_mcp.atlas.apache.mapping import (
    Chosen,
    ConflictCause,
    InConflict,
    MergeWithoutEffect,
    NotExported,
    NotRecognized,
    OtherGlossary,
    ParentCycle,
    Superseded,
    build_export,
)
from agent_skills_mcp.atlas.apache.store import read_snapshot
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.boundary import Refused
from agent_skills_mcp.atlas.builds import BuildFacts
from agent_skills_mcp.atlas.claims import Found, State
from agent_skills_mcp.atlas.coverage import (
    CoverageStatus,
    FailReason,
    PartFailed,
    PartRead,
    PartSkipped,
    SourceCoverage,
    status_of,
)
from agent_skills_mcp.atlas.index import read_merges, read_supports
from agent_skills_mcp.atlas.ledger import Unplanned
from agent_skills_mcp.atlas.precedence import FieldChoice, FieldContent, Precedence, SingleValuedField
from agent_skills_mcp.atlas.queries.writes import utc_text
from agent_skills_mcp.atlas.refs import CodebaseRef, key_of
from agent_skills_mcp.atlas.render import counted, describe
from agent_skills_mcp.atlas.service import AtlasService, MissingRowsFile
from agent_skills_mcp.atlas.statements import Cause, Gap, mentioned_by
from agent_skills_mcp.atlas.support import Support
from agent_skills_mcp.atlas.survey import SourceSurvey
from agent_skills_mcp.atlas.tracking import MappedConnection, TrackedItem
from agent_skills_mcp.deps import GetReaderDep, GetServerSettingsDep, GetStorePathDep, GetWriterDep
from agent_skills_mcp.models.atlas import AnyProjectId, ProjectId
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.text_tools import plain_tool
from agent_skills_mcp.tools.atlas_build import budget_line, opened_service, progress_text, refused, unknown_project
from agent_skills_mcp.tools.atlas_export import default_export_name, read_export, written_export
from agent_skills_mcp.tools.atlas_lookup import (
    Line,
    Stated,
    as_kept,
    by_precedence,
    empty_atlas_refusal,
    facts,
    rendered,
)
from agent_skills_mcp.tools.atlas_track import (
    Page,
    coverage_line,
    coverage_lines,
    describe_connection,
    describe_outcome,
    paged,
)


@dataclass(frozen=True)
class FieldValues:
    """The values that the claims not rejected give one single-valued field: one line for each text."""

    field: SingleValuedField
    values: tuple[Line, ...]


@dataclass(frozen=True)
class NotSelected:
    """A value that the order of its field does not select, with the step that decided against it."""

    line: Line
    decided_at: str


@dataclass(frozen=True)
class Conflict:
    """
    A single-valued field with two or more values. `by_person` is true when a person stated or upheld the claim of
    the selected value. `mentions` counts the claims that mention `element`. The content of the field tells a fact
    conflict from a wording conflict.
    """

    field: SingleValuedField
    selected: Line
    others: tuple[NotSelected, ...]
    by_person: bool
    element: str
    mentions: int


@dataclass(frozen=True)
class OtherEntry:
    """A statement that the export leaves out because of a conflict that no conflict of the report holds."""

    found: Found
    cause: ConflictCause


def conflicts_among(lines: Iterable[Line]) -> list[FieldValues]:
    """
    Each single-valued field that the lines give two or more texts, with one line for each text that holds only the
    claims of that field. One line can hold the claims of two fields, so the claims are collected by field.
    """
    by_field: defaultdict[SingleValuedField, dict[str, list[Stated]]] = defaultdict(dict)
    for line in lines:
        for stated in line.stated:
            if stated.field is not None:
                by_field[stated.field].setdefault(line.text, []).append(stated)
    return [
        FieldValues(field, tuple(Line(text, tuple(stated)) for text, stated in texts.items()))
        for field, texts in by_field.items()
        if len(texts) > 1
    ]


def mention_counts(kept: Iterable[Found]) -> Counter[str]:
    """By key, the count of claims whose statement mentions the element. A claim counts once for each element."""
    return Counter(key for item in kept for key in {key_of(ref) for ref in mentioned_by(item.claim.statement)})


def decided_at(field: SingleValuedField, selected: Support, other: Support) -> str:
    """The step of the order of the field at which the selected claim comes before the other."""
    match field.choice:
        case FieldChoice.precedence:
            return Precedence.of(selected, field.order).deciding_step(Precedence.of(other, field.order)).value
        case FieldChoice.latest:
            return FieldChoice.latest.value
        case _:
            assert_never(field.choice)


def build_conflicts(
    fields: Iterable[FieldValues], supports: Mapping[ClaimId, Support], mentions: Counter[str]
) -> list[Conflict]:
    """
    One conflict for each field, its values in the order of the field, the selected value first. The conflicts that
    no person decided come first, then those that a person decided; in each part the element that more claims
    mention first, then by the field.
    """
    conflicts: list[Conflict] = []
    for item in fields:
        selected, *others = by_precedence(item.values, supports)
        chosen = supports[selected.stated[0].found.claim.id]
        element = item.field.identity[1]
        conflicts.append(
            Conflict(
                field=item.field,
                selected=selected,
                others=tuple(
                    NotSelected(line, decided_at(item.field, chosen, supports[line.stated[0].found.claim.id]))
                    for line in others
                ),
                by_person=Precedence.of(chosen, item.field.order).by_person,
                element=element,
                mentions=mentions[element],
            )
        )
    return sorted(conflicts, key=lambda conflict: (conflict.by_person, -conflict.mentions, conflict.field.identity))


def other_entries(
    not_exported: Iterable[NotExported | InConflict | NotRecognized],
    found: Mapping[ClaimId, Found],
    fields: Iterable[FieldValues],
) -> list[OtherEntry]:
    """Each conflict entry of the export whose claim no value of the fields holds, in the order of the export."""
    held = {stated.found.claim.id for item in fields for line in item.values for stated in line.stated}
    entries: list[OtherEntry] = []
    for entry in not_exported:
        match entry:
            case InConflict(claim=claim, cause=cause) if claim not in held:
                entries.append(OtherEntry(found[claim], cause))
            case InConflict() | NotExported() | NotRecognized():
                continue
            case _:
                assert_never(entry)
    return entries


def cause_words(cause: ConflictCause) -> str:
    match cause:
        case Chosen(selected=selected, step=step):
            return f"the export selected {selected} at the step {step.value}"
        case Superseded(selected=selected):
            return f"the later statement {selected} stands"
        case ParentCycle():
            return "its category closes a parent cycle"
        case OtherGlossary(glossary=glossary):
            return f"its category is in another glossary than {glossary}"
        case MergeWithoutEffect(why=why):
            return f"the merge joins nothing: {why.value}"
        case _:
            assert_never(cause)


def selected_lines(conflict: Conflict) -> list[Line]:
    """The field and its count of mentions, then the selected value."""
    return [
        Line(
            f"{' '.join(conflict.field.identity)} "
            f"({counted(conflict.mentions, 'statement')} mention {conflict.element})",
            (),
        ),
        replace(conflict.selected, text=f"  selected: {conflict.selected.text}"),
    ]


def conflict_lines(conflict: Conflict, supports: Mapping[ClaimId, Support]) -> list[str]:
    """The field and its count of mentions, then each value with its support, the selected value first."""
    lines = [
        *selected_lines(conflict),
        *(
            replace(other.line, text=f"  not selected ({other.decided_at}): {other.line.text}")
            for other in conflict.others
        ),
    ]
    return rendered(lines, supports).splitlines()


@dataclass(frozen=True)
class ConflictParts:
    """The conflicts of the report by part. A question is a fact conflict that no person decided."""

    questions: tuple[Conflict, ...]
    decided: tuple[Conflict, ...]
    wordings: tuple[Conflict, ...]
    """The descriptions with more than one wording that no person decided."""


def conflict_parts(conflicts: Iterable[Conflict]) -> ConflictParts:
    """The conflicts by part, each part in the order of the conflicts."""
    questions: list[Conflict] = []
    wordings: list[Conflict] = []
    decided: list[Conflict] = []
    for conflict in conflicts:
        if conflict.by_person:
            decided.append(conflict)
            continue
        match conflict.field.content:
            case FieldContent.fact:
                questions.append(conflict)
            case FieldContent.wording:
                wordings.append(conflict)
            case _:
                assert_never(conflict.field.content)
    return ConflictParts(tuple(questions), tuple(decided), tuple(wordings))


@dataclass(frozen=True)
class ConflictReport:
    """What the report of conflicts reads: the conflicts in report order, the other entries, the support of each."""

    conflicts: tuple[Conflict, ...]
    others: tuple[OtherEntry, ...]
    supports: Mapping[ClaimId, Support]


def count_line(report: ConflictReport) -> str:
    """
    The first line of the report: the count of each part, or, without any conflict or other entry, the line that
    says so.
    """
    if not report.conflicts and not report.others:
        return (
            "no conflict: no single-valued field has two values, and the export leaves no statement out because of "
            "a conflict"
        )
    parts = conflict_parts(report.conflicts)
    return (
        f"conflicts: {len(parts.questions)} without a decision of a person, {len(parts.wordings)} descriptions with "
        f"more than one wording, {len(parts.decided)} decided by a person, {len(report.others)} other statements not "
        "exported because of a conflict"
    )


def report_lines(report: ConflictReport) -> list[str]:
    """The count line, then the parts: the questions, the conflicts that a person decided, the descriptions with
    more than one wording that no person decided, the other entries."""
    parts = conflict_parts(report.conflicts)
    supports = report.supports
    shown = [
        (
            "without a decision of a person, the most mentioned element first. To decide one, uphold the claim of a "
            "value with atlas_record_verdicts, or state the value with atlas_declare:",
            [line for conflict in parts.questions for line in conflict_lines(conflict, supports)],
        ),
        (
            "decided by a person, with the values that sources state against the decision:",
            [line for conflict in parts.decided for line in conflict_lines(conflict, supports)],
        ),
        (
            "descriptions with more than one wording, without a decision of a person, the most mentioned element "
            "first. The atlas shows and exports the selected wording, so no decision is necessary. To choose another "
            "wording, uphold its claim with atlas_record_verdicts:",
            [line for conflict in parts.wordings for line in conflict_lines(conflict, supports)],
        ),
        (
            "other statements not exported because of a conflict:",
            [
                line
                for entry in report.others
                for line in rendered(
                    [
                        Line(
                            f"  {describe(entry.found.claim.statement)}: {cause_words(entry.cause)}",
                            (Stated(entry.found, "", None),),
                        )
                    ],
                    supports,
                ).splitlines()
            ],
        ),
    ]
    return [count_line(report), *(line for header, lines in shown if lines for line in (header, *lines))]


def read_report(reader: Engine) -> ConflictReport:
    """
    One reader transaction. The claims not rejected, as they read for the kept elements, give the conflicts, as the
    export and the lookups read them. The export gives the other conflict entries.
    """
    with reader.begin() as connection:
        snapshot = read_snapshot(connection)
        found = {
            stored.claim.id: Found(stored.claim, stored.state)
            for stored in snapshot.claims
            if stored.state is not State.rejected
        }
        kept = as_kept(found.values(), read_merges(connection))
        fields = conflicts_among(facts(("", item) for item in kept))
        others = other_entries(build_export(snapshot, AtlasRelease()).not_exported, found, fields)
        supports = read_supports(
            connection,
            [
                *(stated.found for item in fields for line in item.values for stated in line.stated),
                *(entry.found for entry in others),
            ],
        )
    return ConflictReport(tuple(build_conflicts(fields, supports, mention_counts(kept))), tuple(others), supports)


@plain_tool
def atlas_report(
    page: Page = 1,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    List each conflict of the atlas. A conflict is a single-valued field, such as the description of a dataset, to
    which the claims that are not rejected give two or more different values. A conflict of a field that holds the
    words of a source, such as a description, is a wording conflict; each other conflict is a fact conflict. The
    first line counts the conflicts of each part. Then the parts, in this order: the fact conflicts that no person
    decided, the questions, the element that more statements mention first; the conflicts that a person decided,
    with the values that sources state against the decision; the wording conflicts that no person decided, which
    need no decision, in the order of the questions; the other statements that the export leaves out because of a
    conflict, each with its cause. Each conflict shows its selected value first, the value that the export writes
    and that lookups show first, then each other value with the step of the order that decided against it. Each
    value shows its support. To decide a conflict, uphold the claim of a value with atlas_record_verdicts, or state
    the value with atlas_declare. A run does not wait for an answer. Gaps are in atlas_export_gaps and coverage in
    atlas_coverage. One page fits one tool result: read every page. Writes nothing.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := empty_atlas_refusal(reader):
        return refusal
    return paged(report_lines(read_report(reader)), page, settings)


def cut(items: Sequence[str], limit: int, lister: str) -> list[str]:
    """At most `limit` items, then, when the list is cut, a line with the count of the others and the tool that
    lists them all."""
    more = len(items) - limit
    return [*items[:limit], *((f"  ({more} more; {lister} lists them all)",) if more > 0 else ())]


def done_lines(progress: str, facts: BuildFacts) -> list[str]:
    """The text of `atlas_progress`, then the claims of the window and the earlier claims that left force."""
    since = "the first claim" if facts.window.since is None else utc_text(facts.window.since)
    return [
        *progress.splitlines(),
        f"this build, from {since} to {utc_text(facts.window.until)}: {counted(facts.recorded, 'claim')} recorded; "
        f"{counted(facts.left_force, 'claim')} recorded before it stale or rejected now",
    ]


def unread_lines(
    coverage: Sequence[SourceCoverage],
    tracked: Sequence[TrackedItem],
    unplanned: Sequence[Unplanned],
    budget: int | None,
    limit: int,
) -> list[str]:
    """
    The coverage counts, the parts skipped or failed, each tracked system whose rows file is missing, and the
    documents that wait for a plan with the budget line.
    """
    not_read = [
        coverage_line(covered)
        for source in coverage
        for covered in source.parts
        if status_of(covered)[0] is not CoverageStatus.read
    ]
    missing: set[str] = set()
    for source in coverage:
        for covered in source.parts:
            match covered:
                case PartFailed(reason=FailReason.missing):
                    missing.add(source.source)
                case PartFailed() | PartRead() | PartSkipped():
                    continue
                case _:
                    assert_never(covered)
    rows_files = [
        describe_outcome(item.key, MissingRowsFile(item.catalog_path))
        for item in tracked
        if item.catalog_path is not None and item.key in missing
    ]
    waiting = (
        [
            f"{counted(len(unplanned), 'document waits', 'documents wait')} for a plan",
            *(() if budget is None else (budget_line(unplanned, budget),)),
        ]
        if unplanned
        else []
    )
    return [
        *(coverage_lines(coverage)[:1] if coverage else []),
        *cut(not_read, limit, "atlas_coverage"),
        *rows_files,
        *waiting,
    ]


def concept_lines(facts: BuildFacts, terms: Sequence[str], limit: int) -> list[str]:
    """The concepts new in the window, the pairs that the matcher judged the same in it, the terms without assets."""
    return [
        *(
            [
                f"{counted(len(facts.new_concepts), 'new concept')}:",
                *cut([f"  {key}" for key in facts.new_concepts], limit, "atlas_tracked"),
            ]
            if facts.new_concepts
            else []
        ),
        *(
            [
                "judged the same by the matcher:",
                *cut([f"  {pair.subject} and {pair.other}" for pair in facts.same_pairs], limit, "atlas_query"),
            ]
            if facts.same_pairs
            else []
        ),
        *(
            [
                "terms without a dataset or field. The user can merge one into another concept or give it a "
                "definition:",
                *cut([f"  {key}" for key in terms], limit, "atlas_export_gaps"),
            ]
            if terms
            else []
        ),
    ]


def question_lines(report: ConflictReport, limit: int) -> list[str]:
    """The count line of `atlas_report`, then its first questions with the selected value of each."""
    if not report.conflicts and not report.others:
        return []
    questions = conflict_parts(report.conflicts).questions
    return [
        count_line(report),
        *rendered(
            [line for conflict in questions[:limit] for line in selected_lines(conflict)], report.supports
        ).splitlines(),
        "atlas_report lists all of them, each with every value.",
    ]


def unattributed_lines(
    gaps: GapReport, tracked: AbstractSet[str], connections: Sequence[MappedConnection]
) -> list[str]:
    """
    The gaps of an unknown connection, each mapped connection whose system is not tracked, and each mapped
    connection with an identifier whose scope is not known, as an open question. The system of a repo has no
    identifier and no scope: its units run on the whole system, so it is no question.
    """
    subjects: list[str] = []
    for stored in gaps.gaps:
        match stored.claim.statement:
            case Gap(subject=subject, cause=Cause.unknown_connection):
                subjects.append(key_of(subject))
            case _:
                continue
    return [
        *(
            (
                f"{counted(len(subjects), 'statement')} in {counted(len(set(subjects)), 'process', 'processes')} "
                "name a connection that reaches no tracked source, so they are not attributed to a source. The "
                "atlas does not guess a system.",
            )
            if subjects
            else ()
        ),
        *(
            f"{describe_connection(item)}: {item.system} is not tracked. Track it with atlas_track_source."
            for item in connections
            if item.system not in tracked
        ),
        *connection_questions(connections),
    ]


def connection_questions(connections: Sequence[MappedConnection]) -> list[str]:
    """
    One numbered question for each mapped connection with an identifier whose scope is not known. The system of a
    repo has no identifier and no scope: its units run on the whole system, so it is no question.
    """
    open_scopes = [item for item in connections if item.identifier and item.scope is None]
    return [
        f"{number}. {describe_connection(item)}: which parts of {item.system} does it reach?"
        for number, item in enumerate(open_scopes, start=1)
    ]


def gap_count_lines(gaps: GapReport) -> list[str]:
    counts = (len(gaps.failures), len(gaps.assets_without_term), len(gaps.gaps))
    if not any(counts):
        return []
    failures, without_term, stops = counts
    return [
        f"{counted(failures, 'validation failure')}, {counted(without_term, 'dataset or field', 'datasets and fields')} "
        f"without a term, {counted(stops, 'gap')} where a trace stops; atlas_export_gaps lists them"
    ]


def setup_lines(gaps: GapReport, tracked: AbstractSet[str]) -> list[str]:
    """One question for each tracked system that lacks a required field of its type or product."""
    systems = sorted({failure.element for failure in gaps.missing_required if failure.element in tracked})
    return [
        f"{number}. Which database product is {system}?"
        for number, system in enumerate((key for key in systems if key.startswith("system:")), start=1)
    ]


@plain_tool
def atlas_build_report(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    reader: Engine = GetReaderDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    The report of the last build of the project, in parts, each with a header line; a part with nothing to say is
    left out. What the build did: the text of atlas_progress, then the claims recorded in the window of the build
    and the earlier claims that are stale or rejected now. What was not read: the coverage counts, the parts
    skipped or failed, each missing rows file, and the documents that wait for a plan. Concepts: those new in the
    window, the pairs that the matcher judged the same in it, and the terms without a dataset or field. Conflicts:
    the count line of atlas_report and its first questions. Statements without a system: the gaps of an unknown
    connection, the connections to sources that are not tracked, and the open questions of the connection map.
    Gaps: the counts of the gap report. Setup questions: the database product of each tracked system that lacks
    one. The export: written as atlas_export writes it without a path. A list holds at most ten items, and says
    which tool lists them all. The window of a build is the time after the build before up to the call that
    recorded it. A call writes a new build when a claim or a verdict of the project was recorded after the latest
    one, or when the project has none; else it gives the latest build again and writes nothing.
    """
    listed, questions = 10, 5
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    if refusal := empty_atlas_refusal(reader):
        return refusal
    match service.select_tracked(None):
        case []:
            return paged(report_lines(read_report(reader)), 1, settings)
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case list() as tracked:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    facts = service.record_build(datetime.now(UTC))
    gaps = read_export(reader, AtlasRelease()).gaps
    tracked_keys = frozenset(item.key for item in tracked)
    match written_export(store.parent / default_export_name(project), reader, store):
        case Refused(problems=problems):
            export = list(problems)
        case list() as lines:
            export = lines[:1]
        case _ as unreachable:
            assert_never(unreachable)
    parts = [
        ("what the build did:", done_lines(progress_text(service.progress(), listed), facts)),
        (
            "what was not read:",
            unread_lines(service.coverage(None), tracked, service.unplanned(), settings.atlas.run_budget_lines, listed),
        ),
        ("concepts:", concept_lines(facts, gaps.terms_without_asset, listed)),
        ("conflicts:", question_lines(read_report(reader), questions)),
        ("statements without a system:", unattributed_lines(gaps, tracked_keys, service.list_connections())),
        ("gaps:", gap_count_lines(gaps)),
        ("setup questions:", setup_lines(gaps, tracked_keys)),
        ("export:", export),
    ]
    return ToolResult(content="\n".join(line for header, lines in parts if lines for line in (header, *lines)))


def folder_lines(survey: SourceSurvey, limit: int) -> list[str]:
    """Each folder with its counts and languages, then at most `limit` summaries of its files."""
    lines: list[str] = []
    for folder in survey.folders:
        lines.append(
            f"  {folder.folder}: {counted(len(folder.files), 'file')}, {counted(folder.lines, 'line')}, "
            f"{', '.join(folder.languages)}"
        )
        summarized = [found for found in folder.files if found.summary is not None]
        lines.extend(f"    {PurePosixPath(found.path).name}: {found.summary}" for found in summarized[:limit])
        if len(summarized) > limit:
            lines.append(
                f"    ({counted(len(summarized) - limit, 'more summary line', 'more summary lines')} left out)"
            )
    return lines


def part_lines(survey: SourceSurvey) -> list[str]:
    """Each part with its prefixes and description, then the count of the files that no part holds."""
    return [
        *(
            f"  {part.key} over {', '.join(repr(prefix) for prefix in part.prefixes)}"
            + ("" if part.description is None else f": {part.description}")
            for part in survey.picture.parts
        ),
        f"  {counted(survey.without_part, 'tracked file')} in no part",
    ]


def survey_text(survey: SourceSurvey, questions: Sequence[str], limit: int) -> str:
    """The parts of the survey, each with its header line; a part with nothing to show says none."""
    parts = [
        ("folders, each with its files, lines, languages and stored summaries:", folder_lines(survey, limit)),
        (
            "held datasets that another source declares and that the text names, with the files that name each:",
            [f"  {named.key}: {counted(named.files, 'file')}" for named in survey.datasets],
        ),
        (
            "held concepts that the text names by a name or an abbreviation, with the files that name each:",
            [f"  {named.key}: {counted(named.files, 'file')}" for named in survey.concepts],
        ),
        (
            "other codebases of the project that name the same datasets:",
            [f"  {other.codebase}: {counted(other.datasets, 'shared dataset')}" for other in survey.sharing],
        ),
        ("parts:", part_lines(survey)),
        ("setup questions:", [f"  {question}" for question in questions]),
    ]
    return "\n".join(
        (
            f"survey of {survey.codebase}",
            *(line for header, lines in parts for line in (header, *(lines or ["  none"]))),
        )
    )


@plain_tool
def atlas_survey(
    project: ProjectId,
    codebase: Annotated[CodebaseRef, Field(description="The key of a tracked repo, codebase:<codebase>.")],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    reader: Engine = GetReaderDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    The survey of a tracked repo, when it is added and before each plan: of its chosen files, or before a choice of
    the files that atlas_track_repo lists, by their stored text or else their text on disk. Writes nothing. Its
    parts: each folder with its count of files and lines, its languages and the stored summaries of
    its files, a fixed number for each folder; the held datasets that another source declares and that the text
    names; the held concepts that the text names by a name or an abbreviation; the other repos of the project that
    name the same datasets; the parts of the repo with their prefixes and descriptions, and the count of files in no
    part; the setup questions that atlas_build_report asks too. Names match as atlas_find matches text.
    """
    listed = 10
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match service.survey(store, reader, codebase):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case SourceSurvey() as survey:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match service.select_tracked(None):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case list() as tracked:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    gaps = read_export(reader, AtlasRelease()).gaps
    questions = [
        *connection_questions(service.list_connections()),
        *setup_lines(gaps, frozenset(item.key for item in tracked)),
    ]
    return ToolResult(content=survey_text(survey, questions, listed))


ATLAS_REPORT_TOOLS: list[Tool] = [atlas_report, atlas_build_report, atlas_survey]
