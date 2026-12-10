import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from itertools import accumulate
from math import ceil
from pathlib import Path, PurePosixPath
from typing import assert_never

from pydantic import AwareDatetime, TypeAdapter, ValidationError
from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.base import ClaimId, OtherName, StoredRecord, parse_bare_name
from agent_skills_mcp.atlas.boundary import Accepted, Refused, validation_problems
from agent_skills_mcp.atlas.builds import (
    BuildFacts,
    read_build_facts,
    read_latest_build,
    recorded_after,
    window_of_call,
    write_build,
)
from agent_skills_mcp.atlas.catalog import (
    Imported,
    RowsFile,
    definition_document,
    definitions_folder,
    parse_catalog,
    system_of_rows,
)
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Found,
    Inference,
    Passage,
    Person,
    Reading,
    Rejected,
    Report,
    Script,
    State,
    UnrecognizedFinding,
    Upheld,
    claims_quoted_in,
    gone_count,
    holding_unit,
    reading_of,
)
from agent_skills_mcp.atlas.coverage import (
    CoveredPart,
    FailReason,
    PartFailed,
    PartRead,
    SourceCoverage,
    Survey,
    read_coverage,
    surveyed_parts,
    write_coverage,
)
from agent_skills_mcp.atlas.declaration import ControlledStatement, accept_declarations, declared_codebases
from agent_skills_mcp.atlas.index import (
    NamedDataset,
    SeenDocument,
    add_documents,
    add_records,
    assets_with_meaning,
    assume,
    basis_states,
    claim_counts,
    claims_about,
    claims_citing,
    claims_of_document,
    claims_with_ids,
    codebase_of,
    codebases_of_others,
    concept_declarations,
    concept_relations_naming,
    dataset_keys,
    datasets_declared_outside,
    declared_concepts,
    declared_keys,
    describe_dataset,
    document_kind,
    documents_below,
    exact_facts,
    held_claim_ids,
    inference_context,
    inferred_gaps_about,
    inferred_gaps_off_the_trace,
    inferred_on_basis_in_force,
    kept_claims,
    latest_revision,
    mentions_system,
    merge_facts,
    missing_containers,
    names_of,
    open_names_held,
    person_names,
    person_rejected_relations,
    processes_and_rules_declared_by,
    read_glossary_grounding,
    read_merges,
    read_picture,
    record_inferred_in,
    refresh_assuming,
    rejected_persons,
    remove_extracted_claims,
    replaced_inferences,
    required_rules,
    rules_in_scope,
    seen_document,
    seen_renderings,
    settled_containers,
    stated_by_infer_runs,
    stored_text,
    stored_texts,
    things_named_in,
    transcript_of,
    unrecognized_of_document,
    unverified_by_models,
    write_speakers,
)
from agent_skills_mcp.atlas.inference import (
    InferenceContext,
    InferredFinding,
    accept_inferences,
    container_claim,
    exact_joins,
    same_name_joins,
    stated_containers,
)
from agent_skills_mcp.atlas.ledger import (
    ClaimedTask,
    DoneTask,
    EndedLease,
    FailedTask,
    JudgingTask,
    LeaseId,
    Ledger,
    LedgerTransaction,
    PendingTask,
    PlannedUnit,
    Progress,
    ReviewsPlanned,
    SupersededTask,
    Task,
    TaskId,
    TaskKind,
    Unplanned,
)
from agent_skills_mcp.atlas.matching import MatchFacts, MatchJudgment, accept_matches
from agent_skills_mcp.atlas.merge_rules import same_as_by_rules
from agent_skills_mcp.atlas.open_names import OpenNameCount
from agent_skills_mcp.atlas.parts import FileContext
from agent_skills_mcp.atlas.plan import Batch, plan_problems
from agent_skills_mcp.atlas.readers import ReaderVersions, due_readers
from agent_skills_mcp.atlas.refs import (
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    PersonRef,
    SystemRef,
    key_of,
    parse_key,
    path_containers,
    person_name,
)
from agent_skills_mcp.atlas.relink import (
    LinkSearch,
    find_link_candidates,
    read_concept_names,
    read_processed_documents,
    read_rendering_names,
)
from agent_skills_mcp.atlas.render import dataset_lines, field_lines
from agent_skills_mcp.atlas.review import (
    Comparison,
    Judged,
    Judgment,
    RejectedJudgment,
    UpheldJudgment,
    accept_judgments,
    compare_extractions,
    not_held,
    record_verdicts,
)
from agent_skills_mcp.atlas.search import Stamp, read_concept_definitions, read_database_stamp
from agent_skills_mcp.atlas.sources import (
    DeclaredSpeaker,
    NewSpeaker,
    RejectedSpeaker,
    SourceKind,
    SourceKindName,
    kind_of_repo_file,
    person_of_label,
)
from agent_skills_mcp.atlas.statements import (
    Authority,
    AuthorityLevel,
    CodebaseDeclaration,
    Name,
    NameKeptDeclaration,
    PartDeclaration,
    PersonDeclaration,
    PersonRole,
    RuleScope,
    SystemDeclaration,
    comparison_key,
    declared_by,
    declared_on_path,
    named_concepts,
)
from agent_skills_mcp.atlas.submission import (
    Checked,
    Finding,
    Grounding,
    RenderedFields,
    RuleExpression,
    Standing,
    accept_extraction,
    dataset_flows,
    field_answer_problems,
    rule_comparison_datasets,
)
from agent_skills_mcp.atlas.survey import SourceSurvey, survey_of
from agent_skills_mcp.atlas.tracking import (
    FileCount,
    MappedConnection,
    RepoListing,
    StoredSummary,
    TrackedItem,
    compile_pattern,
    connections_in,
    count_field_words,
    delete_connections,
    delete_summaries,
    digest_of,
    is_glossary_like,
    join_names,
    list_document_folders,
    list_files_below,
    list_glossary_documents,
    name_directory,
    parse_owner,
    read_concepts,
    read_connections,
    read_summaries,
    read_tracked,
    read_withdrawn_keys,
    survey_files,
    track,
    untrack,
    walk_files,
    write_connections,
    write_summaries,
)
from agent_skills_mcp.atlas.units import DocumentText, Reader, SourceUnit, Window, document_revision, numbered_lines
from agent_skills_mcp.models.base import parse_slug
from agent_skills_mcp.settings import AtlasSettings


@dataclass(frozen=True)
class CatalogImported:
    """Catalog import counts."""

    claims: int
    definitions: int
    gone: int


@dataclass(frozen=True)
class SourcesAdded:
    """Source add counts."""

    files: int
    not_text: int
    unreadable: int
    gone: int


@dataclass(frozen=True)
class FilesRead:
    """What one read of the files of a source added, and each file it tried with its outcome, by document name."""

    added: SourcesAdded
    attempted: Mapping[str, PartRead | PartFailed]


@dataclass(frozen=True)
class Relinked:
    """Done extract units opened again for a concept."""

    batch: str
    documents: int
    units: int
    lines: int


@dataclass(frozen=True)
class DatasetsAdded:
    """Dataset add counts."""

    datasets: int
    gone: int


@dataclass(frozen=True)
class RunCounts:
    """What one rule of the exact inference changed of its joins."""

    added: int
    """New inferred claims."""
    restated: int
    """Inferred claims that it states again."""
    withdrawn: int
    """Inferred claims that no longer follow."""


@dataclass(frozen=True)
class Inferred:
    """What one run of the exact inference changed."""

    joins: RunCounts
    """The counts of the inferred joins."""
    merges: RunCounts
    """The counts of the merges that exact rules show."""
    gaps_withdrawn: int
    """Inferred gaps whose subject is no longer where a trace stops."""
    containers: tuple[str, ...]
    """The key of each container on the key path of an element in force that no claim in force declared."""


@dataclass(frozen=True)
class Planned:
    tasks: int
    batches: int


@dataclass(frozen=True)
class AtlasProgress:
    tasks: Progress
    claims: dict[State, int]


@dataclass(frozen=True)
class Assignment:
    """A claimed task and its known things."""

    task: ClaimedTask
    declared: tuple[str, ...]
    datasets: tuple[NamedDataset, ...]
    left_out: int
    open_names: tuple[OpenNameCount, ...]
    """The names of the open forms that the atlas holds, most used first."""
    answers_each_field: bool
    """An extract task of a dataset rendering: each field line of the unit needs an answer."""
    connections: tuple[MappedConnection, ...] = ()
    scopes: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """Each tracked system that has scopes, with them."""
    inference: InferenceContext | None = None
    """For an infer task: the claims that its statements can rest on, and where the upstream trace stops."""
    again: bool = False
    """The worker held the task already: the claim handed it again, under its lease, and no second task."""
    context: FileContext | None = None
    """For a file of a codebase: what the codebase and the part of the file do."""


@dataclass(frozen=True)
class ConnectionMap:
    """The connections of a project after a change."""

    connections: tuple[MappedConnection, ...]
    forgotten: int
    units: int = 0
    """Done extract units that name a changed connection and wait again."""
    lines: int = 0


@dataclass(frozen=True)
class WrongTask:
    """No task or wrong stage."""

    lease: LeaseId
    task: Task | None


@dataclass(frozen=True)
class Refusal:
    """Nothing entered the atlas. With no attempt left, the task failed."""

    problems: tuple[str, ...]
    attempts_left: int


@dataclass(frozen=True)
class FindingsRefused:
    """The accepted findings entered the atlas. With no attempt left and nothing accepted, the task failed."""

    accepted: int
    problems: tuple[str, ...]
    attempts_left: int
    held: int
    """Accepted findings whose statements the atlas held already."""
    notes: tuple[str, ...] = ()
    """What the boundary changed in the accepted findings, and the containers that the atlas stated."""


@dataclass(frozen=True)
class StoredFindings:
    """
    The findings of a claimed task, checked, the claims that entered the atlas, the count of accepted findings whose
    statements the atlas held already, and the notes on the containers that the atlas stated.
    """

    checked: Checked
    new_claims: tuple[Claim, ...]
    held: int
    notes: tuple[str, ...]


@dataclass(frozen=True)
class FindingsHeld:
    """
    An argument that the tool does not take held content, so the extract or review task stays open and the call used
    no attempt. The accepted findings entered the atlas.
    """

    task: ClaimedTask
    accepted: int
    held: int
    """Accepted findings whose statements the atlas held already."""
    notes: tuple[str, ...]
    """What the boundary changed in the accepted findings, and the containers that the atlas stated."""


@dataclass(frozen=True)
class SetHeld:
    """
    An argument that the tool does not take held content, so the task stays open and the call used no attempt. The
    task takes its judgments or its inferred findings as one complete set, so the call recorded nothing.
    """

    task: ClaimedTask | JudgingTask


@dataclass(frozen=True)
class Extracted:
    """`dropped`: refused findings left out when the attempts ran out."""

    claims: int
    """New claims."""
    held: int
    """Accepted findings whose statements the atlas held already."""
    dropped: int = 0
    notes: tuple[str, ...] = ()
    """What the boundary changed in the accepted findings, and the containers that the atlas stated."""


@dataclass(frozen=True)
class Reviewed:
    """Non-empty `comparison.to_judge`: waiting for judgments."""

    comparison: Comparison
    held: int
    """Accepted findings whose statements the atlas held already: those that uphold a claim among them."""
    dropped: int = 0
    notes: tuple[str, ...] = ()
    """What the boundary changed in the accepted findings, and the containers that the atlas stated."""


@dataclass(frozen=True)
class JudgmentsRecorded:
    verdicts: int


@dataclass(frozen=True)
class Untracked:
    deleted_tasks: int
    """Open and failed tasks deleted. Zero while another project tracks the key."""


@dataclass(frozen=True)
class BuildReset:
    """Counts of what a reset deleted."""

    tasks: int
    claims: int
    verdicts: int
    summaries: int


class TrackState(StrEnum):
    """
    From the database alone: tracked, with no document read; waiting, with lines of a document read that wait to be
    extracted; building, with an open task; built, with each line of its documents extracted; no rows file, a system
    that holds no document of its own to read, whose facts the sources that name it state.
    """

    tracked = "tracked"
    waiting = "waiting"
    building = "building"
    built = "built"
    no_rows_file = "no rows file: the sources that name it state its facts"


@dataclass(frozen=True)
class TrackedThing:
    item: TrackedItem
    state: TrackState


@dataclass(frozen=True)
class TrackedList:
    things: tuple[TrackedThing, ...]
    concepts: tuple[tuple[str, str | None], ...]
    claims: dict[State, int]


@dataclass(frozen=True)
class NoPatterns:
    """A tracked repo whose files are not chosen. Nothing of it is read."""


@dataclass(frozen=True)
class RepoFiles:
    item: TrackedItem
    listing: RepoListing


@dataclass(frozen=True)
class SummaryBatch:
    """Files that one summarizer reads whole in one call, and their estimated tokens."""

    files: tuple[str, ...]
    tokens: int


@dataclass(frozen=True)
class RepoSummaries:
    """
    The files below a folder of a repo against the stored summaries: `summarized` holds the files whose summary
    matches their content, `unsummarized` the files without a summary or changed since, packed into batches,
    `not_text` the files that are not text, `generated` the machine-generated files that no summary pass reads.
    """

    summarized: tuple[tuple[str, str], ...]
    unsummarized: tuple[SummaryBatch, ...]
    not_text: tuple[str, ...]
    skipped: tuple[PurePosixPath, ...]
    generated: tuple[PurePosixPath, ...]


@dataclass(frozen=True)
class SummariesRecorded:
    recorded: int
    not_read: tuple[str, ...]


@dataclass(frozen=True)
class WholeText:
    text: str


@dataclass(frozen=True)
class PartText:
    """The lines of a file that fit one batch, when the whole file does not."""

    text: str
    lines: int
    total_lines: int


@dataclass(frozen=True)
class FileText:
    """The text of a file to summarize."""

    path: str
    content: WholeText | PartText


@dataclass(frozen=True)
class MissingRowsFile:
    path: Path


@dataclass(frozen=True)
class MissingDocuments:
    """The file or folder of a document source is not there."""

    path: Path


@dataclass(frozen=True)
class StoredTranscript:
    """A transcript, which registration stores: the count of its stored documents that wait to be extracted."""

    waiting: int


@dataclass(frozen=True)
class SourceEstimate:
    """What a build reads of one tracked repo, document source or transcript."""

    key: str
    files: FileCount | NoPatterns | MissingDocuments | StoredTranscript


@dataclass(frozen=True)
class ReadAtRegistration:
    """A transcript, read when it was registered: a build reads no file of it."""


@dataclass(frozen=True)
class NoRowsFile:
    """A tracked system without a rows file: nothing of it to import."""


type ItemOutcome = (
    SourcesAdded
    | CatalogImported
    | MissingRowsFile
    | MissingDocuments
    | ReadAtRegistration
    | NoPatterns
    | NoRowsFile
    | Refused
)


@dataclass(frozen=True)
class TrackedRead:
    key: str
    outcome: ItemOutcome
    again: int
    """Documents of the item that a newer version of their reader reads again."""


@dataclass(frozen=True)
class GivenSpeaker:
    """What the user gives for one speaker label: the person it names, the person's role and authority."""

    person: PersonRef | None
    role: str | None
    authority: AuthorityLevel | None


@dataclass(frozen=True)
class GivenPerson:
    """A speaker label that the user gave, and the key of the person it names."""

    label: str
    person: str


@dataclass(frozen=True)
class SpeakerWithoutPerson:
    """A speaker label that the user gave, whose person is not declared, and why."""

    label: str
    person: str
    reason: str


@dataclass(frozen=True)
class TranscriptRegistered:
    """
    A transcript stored as written: its document, revision, the declared person of each label that the user gave,
    gone documents, the given labels without a declared person, and the problems of the user's statements that the store refused.
    """

    key: str
    document: str
    revision: str
    given: tuple[GivenPerson, ...]
    gone: int
    without_person: tuple[SpeakerWithoutPerson, ...]
    unrecorded: tuple[str, ...]


@dataclass(frozen=True)
class LeftOutTranscript:
    """A file below a folder of transcripts that is not tracked, with the reason."""

    path: PurePosixPath
    reason: str


@dataclass(frozen=True)
class TranscriptsRegistered:
    """The transcripts of the files below a folder, and each file left out with its reason."""

    registered: tuple[TranscriptRegistered, ...]
    left_out: tuple[LeftOutTranscript, ...]


@dataclass(frozen=True)
class ConceptCandidates:
    files: tuple[str, ...]
    words: tuple[tuple[str, int], ...]


def text_of_file(path: Path) -> str | None:
    """None if not UTF-8."""
    return text_of_bytes(path.read_bytes())


def tokens_of(data: bytes, bytes_per_token: float) -> int:
    """An estimate of the tokens of a file's text, rounded up."""
    return ceil(len(data) / bytes_per_token)


def pack_batches(sizes: Sequence[tuple[str, int]], budget: int) -> list[SummaryBatch]:
    """
    Pack files, in their order, into batches of at most `budget` estimated tokens, so that files of one folder
    share a batch. A file larger than the budget gets a batch of its own.
    """
    batches: list[SummaryBatch] = []
    for path, tokens in sizes:
        match batches:
            case [*_, SummaryBatch(files=files, tokens=used)] if used + tokens <= budget:
                batches[-1] = SummaryBatch((*files, path), used + tokens)
            case _:
                batches.append(SummaryBatch((path,), tokens))
    return batches


def part_of_text(text: str, budget_bytes: int) -> WholeText | PartText:
    """The whole text, or its first whole lines that fit `budget_bytes`."""
    if len(text.encode("utf-8")) <= budget_bytes:
        return WholeText(text)
    lines = text.splitlines(keepends=True)
    kept = sum(1 for total in accumulate(len(line.encode("utf-8")) for line in lines) if total <= budget_bytes)
    return PartText("".join(lines[:kept]), kept, len(lines))


def text_of_bytes(data: bytes) -> str | None:
    """None if not UTF-8."""
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def files_below(root: Path, pattern: str, *, excluding: bool = False) -> list[Path]:
    """Follows symlinks. A pattern without wildcard names one file. `excluding`: none in an excluded directory."""
    resolved_root = root.resolve()
    # Excluding walks the tree itself, so an excluded directory is never entered.
    if not any(char in pattern for char in "*?"):
        # One named file: read wherever it is, an excluded directory included.
        found: Iterable[Path] = (root / pattern,)
        return [path for path in found if path.is_file() and path.resolve().is_relative_to(resolved_root)]
    wanted = compile_pattern(pattern)
    found = (
        (root / relative for relative in walk_files(root) if wanted.fullmatch(relative.as_posix()))
        if excluding
        else root.glob(pattern)
    )
    return sorted(path for path in found if path.is_file() and path.resolve().is_relative_to(resolved_root))


def chosen_files(root: Path, patterns: Sequence[str]) -> list[PurePosixPath]:
    """The files that the patterns name below the root, outside excluded directories, relative to the root."""
    return [
        PurePosixPath(path.relative_to(root).as_posix())
        for pattern in patterns
        for path in files_below(root, pattern, excluding=True)
    ]


def count_files(root: Path, relative: Iterable[PurePosixPath], home_key: str, seen: Mapping[str, str]) -> FileCount:
    """New, changed and unchanged text files, each a path relative to the root, against the revisions seen."""
    texts = {
        f"{home_key}/{path.as_posix()}": text
        for path in sorted(set(relative))
        if (text := text_of_file(root / path)) is not None
    }
    new = [text for document, text in texts.items() if document not in seen]
    changed = [
        text for document, text in texts.items() if document in seen and seen[document] != document_revision(text)
    ]
    return FileCount(new=len(new), changed=len(changed), unchanged=len(texts) - len(new) - len(changed))


def document_source_files(path: Path) -> tuple[Path, Survey] | None:
    """
    The folder of a document source and the survey of its files below it: the file alone, or each file below the
    folder outside excluded, dot and ignored folders. None when nothing is at the path.
    """
    if path.is_file():
        return path.parent, Survey((PurePosixPath(path.name),), (), (), ())
    if path.is_dir():
        return path, survey_files(path)
    return None


def read_file_text(document: str, path: Path) -> str | PartFailed:
    """The text of a file, or why it could not be read."""
    try:
        text = text_of_file(path)
    except OSError:
        return PartFailed(document, FailReason.unreadable)
    return PartFailed(document, FailReason.not_text) if text is None else text


def added_counts(attempted: Mapping[str, PartRead | PartFailed], gone: int) -> SourcesAdded:
    failed = Counter(outcome.reason for outcome in attempted.values() if isinstance(outcome, PartFailed))
    return SourcesAdded(
        files=len(attempted) - failed.total(),
        not_text=failed[FailReason.not_text],
        unreadable=failed[FailReason.unreadable],
        gone=gone,
    )


def documents_to_read(current: Sequence[DocumentText], seen: Mapping[str, SeenDocument]) -> list[DocumentText]:
    """
    The documents that need a reading: each new or changed text, each seen document that is gone, as its empty
    text, and each text that one of its readers read at an older version. A document that is gone stays gone.
    """
    present = {source.document for source in current}
    gone = [
        DocumentText(found.document, "", found.about, found.kind, found.reader, found.readers)
        for found in seen.values()
        if found.document not in present
    ]
    return [
        source
        for source in (*current, *gone)
        if (before := seen.get(source.document)) is None
        or before.revision != source.revision
        or due_readers(before.readers, source.readers)
    ]


def claims_of_unit(connection: Connection, tasks: LedgerTransaction, unit: SourceUnit) -> list[Found]:
    """Unit claims, kept ones included."""
    kept = kept_claims(connection, unit.document)
    kept_ids = {found.claim.id for found in kept}
    cited = [found for found in claims_citing(connection, unit.window) if found.claim.id not in kept_ids]
    latest = latest_revision(connection, unit.document)
    if latest != unit.revision:
        return cited
    units = tasks.extract_units(unit.document, unit.revision)
    here = unit.window
    return [
        *cited,
        *(
            found
            for found in kept
            if (holding := holding_unit(found.claim, units)) is not None and holding.window == here
        ),
    ]


def reviewed_by_model(found: Found) -> bool:
    match found.claim.producer:
        case Script():
            return False
        case Agent() | Person():
            return True
        case _:
            assert_never(found.claim.producer)


def standing_of(document_claims: Sequence[Found], text: str) -> Standing:
    """
    What a finding repeats of the document: the statements in force, and the cause of each claim out of force. A
    rejected claim whose quote the text still holds keeps its statement out of force, as `held_statements` does.
    """
    out_of_force_ids: dict[ClaimId, str] = {}
    for found in document_claims:
        match found.state:
            case State.rejected:
                out_of_force_ids[found.claim.id] = "a person rejected the claim that states it"
            case State.stale:
                out_of_force_ids[found.claim.id] = "the claim that states it is stale"
            case State.unverified | State.upheld | State.contested:
                pass
            case _:
                assert_never(found.state)
    rejected = [found.claim for found in document_claims if found.state is State.rejected]
    quoted = set(claims_quoted_in(text, rejected))
    return Standing(
        in_force={comparison_key(found.claim.statement) for found in document_claims if found.state.in_force},
        out_of_force={
            comparison_key(claim.statement): out_of_force_ids[claim.id] for claim in rejected if claim.id in quoted
        },
        out_of_force_ids=out_of_force_ids,
    )


def grounding_of(
    connection: Connection, project: str, findings: Sequence[Finding], unit: SourceUnit, held: Sequence[Claim]
) -> Grounding:
    """
    Index facts findings must match, and the system of the repo of the document. Each element that a claim of
    `held` declares counts as declared, with the containers on its key path, unless the claim stays out of force:
    a review task holds the findings of its earlier calls until the comparison.
    """
    flows = dataset_flows(finding.statement for finding in findings)
    sources = {key_of(flow.source) for flow in flows}
    targets = {key_of(flow.target) for flow in flows}
    standing = standing_of(claims_of_document(connection, unit.document), unit.text)
    declared = declared_keys(connection) | {
        key_of(ref) for claim in held if standing.lapse(claim) is None for ref in declared_on_path(claim.statement)
    }
    return Grounding(
        declared=declared,
        required_rules={source: tuple(required_rules(connection, source)) for source in sorted(sources)},
        rules_in_scope={
            dataset: tuple(
                RuleExpression(rule=rule.rule, expression=rule.expression)
                for rule in rules_in_scope(connection, dataset)
            )
            for dataset in rule_comparison_datasets(findings, declared)
        },
        held_scopes=tuple(
            found.claim.statement
            for target in sorted(targets)
            for found in claims_about(connection, target)
            if found.state.in_force
            and isinstance(found.claim.statement, RuleScope)
            and key_of(found.claim.statement.scope) == target
        ),
        glossaries=read_glossary_grounding(
            connection, project, named_concepts(finding.statement for finding in findings)
        ),
        repo_system=repo_system_of(connection, project, unit.document),
        standing=standing,
        codebases_of_others=codebases_of_others(connection, project),
        transcript=transcript_of(connection, unit.document, unit.revision),
        rendering=document_kind(connection, unit.document, unit.revision) == SourceKind.rendering,
    )


def repo_system_of(connection: Connection, project: str, document: str) -> SystemRef | None:
    """The system that a statement of the document's repo runs on when it names no connection, if mapped."""
    match connections_in(read_connections(connection, project), codebase_of(connection, project, document)).get(""):
        case MappedConnection(system=system):
            return TypeAdapter(SystemRef).validate_python(system, context=StoredRecord())
        case None:
            return None
        case _ as unreachable:
            assert_never(unreachable)


def named_claims(judgments: Iterable[Judgment]) -> set[str]:
    """Ids judged or named as replacements."""
    named: set[str] = set()
    for judgment in judgments:
        named.add(judgment.claim)
        match judgment:
            case RejectedJudgment(replacement=replacement) if replacement is not None:
                named.add(replacement)
            case UpheldJudgment() | RejectedJudgment():
                pass
            case _:
                assert_never(judgment)
    return named


def scopes_of(connection: Connection, project: str, key: str) -> tuple[str, ...]:
    """The scopes of a tracked thing. Empty: all of it, or not tracked."""
    return next((item.scopes for item in read_tracked(connection, project) if item.key == key), ())


def reach_of(mapped: MappedConnection | None) -> tuple[str, str | None] | None:
    """What decides the dataset keys of a statement on the connection. None: not mapped."""
    return None if mapped is None else (mapped.system, mapped.scope)


def changed_reach(before: Mapping[str, MappedConnection], after: Mapping[str, MappedConnection]) -> list[str]:
    """The identifiers that reach another system or scope than before, or that were added or forgotten."""
    return sorted(
        identifier
        for identifier in before.keys() | after.keys()
        if reach_of(before.get(identifier)) != reach_of(after.get(identifier))
    )


def withdrawn_folders(connection: Connection) -> list[str]:
    """Document folders of the keys that no project tracks any more. Their documents wait for no plan."""
    return [folder for key in sorted(read_withdrawn_keys(connection)) for folder in list_document_folders(key)]


def task_of_lease(tasks: LedgerTransaction, lease: LeaseId) -> Task | EndedLease | None:
    try:
        return tasks.task_of_lease(lease)
    except KeyError:
        return None


class AtlasService:
    """Build operations of one project."""

    def __init__(self, writer: Engine, settings: AtlasSettings, project: str, readers: ReaderVersions) -> None:
        self.writer = writer
        self.settings = settings
        self.project = project
        self.readers = readers
        self.ledger = Ledger(settings)
        self.before: Stamp | None = None
        self.touched: set[str] = set()
        self.ended = False
        """A task left the open states."""

    def add(
        self,
        connection: Connection,
        claims: Iterable[Claim] = (),
        verdicts: Iterable[Upheld | Rejected] = (),
        readings: Iterable[Reading] = (),
        restated: Iterable[str] = (),
        withdrawn: Iterable[str] = (),
    ) -> None:
        """Keep stamp and touched keys for the search index."""
        if self.before is None:
            self.before = read_database_stamp(connection)
        self.touched |= add_records(connection, self.project, claims, verdicts, readings, restated, withdrawn)

    def agent_text(self, document: str, text: str, about: str, kind: str) -> DocumentText:
        """The text of a document whose claims an agent extracts, with the current readers of its kind."""
        return DocumentText(document, text, about, kind, Reader.agent, self.readers.readers_of(Reader.agent))

    def assume_connections(self, connection: Connection, checked: Checked, document: str) -> None:
        """
        Record, for each accepted finding, the reach of the connections that it named, on its claim, or else on
        the claims in force of the document that state the same. They were stated again under the current map.
        A finding that named no connection, and whose claim mentions a thing of the system of the document's repo,
        took that system: the connection of the empty identifier.
        """
        stored = held_claim_ids(connection, [claim.id for claim in checked.claims])
        held = [found for found in claims_of_document(connection, document) if found.state.in_force]
        mapped = connections_in(
            read_connections(connection, self.project), codebase_of(connection, self.project, document)
        )
        repo_system = mapped.get("")
        for claim, identifiers in zip(checked.claims, checked.connections, strict=True):
            statement = comparison_key(claim.statement)
            same = [found.claim.id for found in held if comparison_key(found.claim.statement) == statement]
            for claim_id in [claim.id] if claim.id in stored else same:
                taken = (
                    ("",)
                    if not identifiers
                    and repo_system is not None
                    and mentions_system(connection, claim_id, repo_system.system)
                    else identifiers
                )
                assume(connection, self.project, claim_id, taken)

    def refresh_reach(
        self, connection: Connection, changed: Mapping[str, Sequence[str]], outside: Sequence[str]
    ) -> tuple[int, int]:
        """
        The reach of identifiers changed, given by repo and for the documents outside every repo: recompute the
        claims that took it from the map, and extract again the done units of each repo that name one of its
        identifiers. Returns the counts of reopened units and of their lines.
        """
        identifiers = sorted({*outside, *(identifier for named in changed.values() for identifier in named)})
        if not identifiers:
            return 0, 0
        if self.before is None:
            self.before = read_database_stamp(connection)
        self.touched |= refresh_assuming(connection, self.project, identifiers)
        return self.ledger.transaction(connection).reopen_naming(changed)

    def read_documents(
        self,
        connection: Connection,
        tasks: LedgerTransaction,
        current: Sequence[DocumentText],
        seen: Mapping[str, SeenDocument],
        producer: Script,
        now: AwareDatetime,
    ) -> list[Reading]:
        """
        Store texts and read the new and changed documents, the gone ones, and those that a newer version of a
        reader reads. A document of another revision ends its old tasks. A document read again at its revision
        ends its tasks of that revision too, so a plan names its units again.
        """
        to_read = documents_to_read(current, seen)
        add_documents(connection, to_read)
        readings = [
            reading_of(
                source.document,
                source.text,
                source.readers,
                claims_of_document(connection, source.document),
                unrecognized_of_document(connection, source.document),
                producer,
                now,
            )
            for source in to_read
        ]
        for reading in readings:
            self.ended |= tasks.supersede(reading.document, reading.revision) > 0
            before = seen.get(reading.document)
            if before is not None and before.revision == reading.revision:
                self.ended |= tasks.read_again(reading.document, reading.revision) > 0
        self.add(connection, readings=readings)
        return readings

    def declare(
        self,
        statements: Mapping[int, ControlledStatement],
        report: Report,
        producer: Agent | Person,
        now: AwareDatetime,
    ) -> Accepted | Refused:
        """Record each statement, by its position, that has no problem. See `accept_declarations`."""
        with self.writer.begin() as connection:
            return self.declare_in(connection, statements, report, producer, now)

    def written_names(self, keys: Iterable[str]) -> dict[str, frozenset[str]]:
        """By key, the written names of its declarations that keep one and that are not rejected."""
        with self.writer.begin() as connection:
            return {
                key: frozenset(
                    statement.name
                    for found in claims_about(connection, key)
                    if isinstance(statement := found.claim.statement, NameKeptDeclaration)
                    and statement.name is not None
                    and found.state is not State.rejected
                )
                for key in keys
            }

    def declare_in(
        self,
        connection: Connection,
        statements: Mapping[int, ControlledStatement],
        report: Report,
        producer: Script | Agent | Person,
        now: AwareDatetime,
    ) -> Accepted | Refused:
        taken = codebases_of_others(connection, self.project)
        claimed = [key for key in declared_codebases(statements.values()) if key in taken]
        if claimed:
            return Refused(tuple(f"{key} belongs to another project" for key in claimed))
        glossaries = read_glossary_grounding(connection, self.project, named_concepts(statements.values()))
        parted = {
            key_of(statement.ref.container)
            for statement in statements.values()
            if isinstance(statement, PartDeclaration)
        }
        parts = {codebase: read_picture(connection, codebase).parts for codebase in parted}
        result = accept_declarations(statements, report, declared_keys(connection), glossaries, parts, producer, now)
        match result:
            case Accepted(claims=claims):
                self.add(connection, claims=claims)
            case Refused():
                pass
            case _:
                assert_never(result)
        return result

    def track_repo(
        self, root: Path, name: str | None, patterns: Sequence[str] | None, owner: str | None, now: AwareDatetime
    ) -> CodebaseRef | Refused:
        """Declare and track a codebase. Reads no file below the root."""
        if not root.is_dir():
            return Refused((f"{root} is not a directory",))
        written = root.name if name is None else name
        try:
            declaration = CodebaseDeclaration.model_validate(
                {"kind": "codebase", "ref": {"kind": "codebase", "codebase": written}}
            )
        except ValidationError:
            return Refused((f"{written!r} holds no letter or digit: pass a name with one",))
        script = Script(kind="script", name="track")
        with self.writer.begin() as connection:
            codebase = declaration.ref
            key = key_of(codebase)
            report = Report(kind="report", origin="user", content=f"Track the repository at {root} as {key}.")
            match self.declare_in(connection, {0: declaration}, report, script, now):
                case Refused() as refused:
                    return refused
                case Accepted():
                    track(connection, self.project, key, SourceKind.code, root, None, patterns, parse_owner(owner), now)
                case _ as unreachable:
                    assert_never(unreachable)
        return codebase

    def track_source(
        self,
        name: str,
        catalog_path: Path | None,
        owner: str | None,
        now: AwareDatetime,
        scopes: Sequence[Sequence[str]] | None = None,
        part_of: str | None = None,
    ) -> SystemRef | Refused:
        """
        Declare and track a system, as part of another declared system if given. Each scope is the first names of
        the dataset paths in use. Reads no file.
        """
        parent = None if part_of is None else {"kind": "system", "system": part_of}
        try:
            declaration = SystemDeclaration.model_validate(
                {"kind": "system", "ref": {"kind": "system", "system": name}, "part_of": parent}
            )
        except ValidationError as error:
            return Refused(validation_problems(error))
        script = Script(kind="script", name="track")
        with self.writer.begin() as connection:
            system = declaration.ref
            key = key_of(system)
            report = Report(kind="report", origin="user", content=f"Track the source {key}.")
            match self.declare_in(connection, {0: declaration}, report, script, now):
                case Refused() as refused:
                    return refused
                case Accepted():
                    joined = None if scopes is None else sorted({join_names(names) for names in scopes if names})
                    before = scopes_of(connection, self.project, key)
                    track(
                        connection,
                        self.project,
                        key,
                        SourceKind.catalog,
                        None,
                        catalog_path,
                        None,
                        parse_owner(owner),
                        now,
                        joined,
                    )
                    if scopes_of(connection, self.project, key) != before:
                        # The scopes of a system are part of the reach of each connection to it.
                        mapped = read_connections(connection, self.project)
                        repos = [
                            item.key
                            for item in read_tracked(connection, self.project)
                            if item.key.startswith("codebase:")
                        ]
                        reaching = {
                            repo: [
                                item.identifier for item in connections_in(mapped, repo).values() if item.system == key
                            ]
                            for repo in repos
                        }
                        outside = [
                            item.identifier for item in connections_in(mapped, None).values() if item.system == key
                        ]
                        self.refresh_reach(connection, reaching, outside)
                case _ as unreachable:
                    assert_never(unreachable)
        return system

    def track_documents(
        self, path: Path, name: str | None, kind: SourceKindName, owner: str | None, now: AwareDatetime
    ) -> str | Refused:
        """
        Track a file or a folder of written text outside every tracked repo as a document source of the kind.
        Reads no file. Returns its key.
        """
        if not path.exists():
            return Refused((f"{path} is neither a file nor a folder",))
        match kind:
            case SourceKind.catalog | SourceKind.transcript | SourceKind.rendering:
                return Refused((f"the kind {kind.value} has a reader of its own: track that source with its own tool",))
            case SourceKind.document | SourceKind.code | OtherName():
                pass
            case _:
                assert_never(kind)
        try:
            key = f"documents:{name_directory(path) if name is None else parse_bare_name(parse_slug(name))}"
        except ValueError:
            return Refused((f"{path} gives no name: pass one",))
        with self.writer.begin() as connection:
            inside = [
                item.key
                for item in read_tracked(connection, self.project)
                if item.root is not None and path.resolve().is_relative_to(item.root.resolve())
            ]
            if inside:
                return Refused((f"{path} is inside the tracked repo {inside[0]}: choose its files there",))
            track(connection, self.project, key, kind.value, None, None, None, parse_owner(owner), now, None, path)
        return key

    def track_transcript(
        self, path: Path, name: str | None, given: Mapping[str, GivenSpeaker], now: AwareDatetime
    ) -> TranscriptRegistered | Refused:
        """
        Track a transcript and store its text now, as written: it parses no label. For each label that the user
        gave: declares, by a script, its person when undeclared, with the label as its name; states the label as a
        name of the person when the given key is not the key of the label; and records the role and authority as the
        user's statements. A label whose person stays undeclared, as when a person rejected its declaration, gets no
        name, role or authority. Registering it again reads the file again.
        """
        try:
            data = path.read_bytes()
        except OSError:
            return Refused((f"{path} is not a file that can be read",))
        text = text_of_bytes(data)
        if text is None:
            return Refused((f"{path} is not UTF-8 text",))
        try:
            key = f"transcript:{parse_bare_name(parse_slug(path.stem if name is None else name))}"
        except ValueError:
            return Refused((f"{path} gives no transcript name: pass one",))
        stored = "".join(f"{line}\n" for line in numbered_lines(unicodedata.normalize("NFC", text)))
        labels = {label.strip(): speaker for label, speaker in given.items()}
        persons: dict[str, PersonRef] = {}
        for label, speaker in labels.items():
            match speaker.person:
                case PersonRef() as person:
                    persons[label] = person
                case None:
                    persons[label] = PersonRef(kind="person", person=person_name(label))
                case _ as unreachable:
                    assert_never(unreachable)
        document = f"{key}/{path.name}"
        revision = document_revision(stored)
        script = Script(kind="script", name="add-transcript")
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            track(connection, self.project, key, SourceKind.transcript, None, None, None, None, now, None, path)
            seen = {found.document: found for found in documents_below(connection, key)}
            current = [self.agent_text(document, stored, key, SourceKind.transcript)]
            readings = self.read_documents(connection, tasks, current, seen, script, now)
            declared_before = declared_keys(connection)
            new_persons: dict[str, tuple[str, PersonRef]] = {}
            for label, person in persons.items():
                new_persons.setdefault(key_of(person), (label, person))
            declarations = [
                PersonDeclaration(kind="person", ref=person, name=label)
                for person_key, (label, person) in new_persons.items()
                if person_key not in declared_before
            ]
            reason = "its person is not declared: a person rejected the declaration"
            if declarations:
                report = Report(kind="report", origin="transcript", content=f"The speakers of {document}.")
                match self.declare_in(connection, dict(enumerate(declarations)), report, script, now):
                    case Refused(problems=problems) | Accepted(problems=problems) if problems:
                        reason = "; ".join(problems)
                    case Refused() | Accepted():
                        pass
                    case _ as unreachable:
                        assert_never(unreachable)
            declared = declared_keys(connection)
            undeclared = {label for label, person in persons.items() if key_of(person) not in declared}
            stated = [
                statement
                for label, speaker in labels.items()
                if label not in undeclared
                for statement in (
                    *(
                        ()
                        if persons[label].person == person_name(label)
                        else (Name(kind="name", subject=persons[label], name=label),)
                    ),
                    *(
                        ()
                        if speaker.role is None
                        else (PersonRole(kind="person_role", subject=persons[label], role=speaker.role),)
                    ),
                    *(
                        ()
                        if speaker.authority is None
                        else (Authority(kind="authority", subject=persons[label], authority=speaker.authority),)
                    ),
                )
            ]
            unrecorded: tuple[str, ...] = ()
            if stated:
                report = Report(kind="report", origin="user", content=f"The speakers of {document}, as the user said.")
                match self.declare_in(connection, dict(enumerate(stated)), report, script, now):
                    case Refused(problems=problems) | Accepted(problems=problems):
                        unrecorded = problems
                    case _ as unreachable:
                        assert_never(unreachable)
            write_coverage(connection, self.project, key, [PartRead(document)])
        return TranscriptRegistered(
            key=key,
            document=document,
            revision=revision,
            given=tuple(
                GivenPerson(label, key_of(person)) for label, person in persons.items() if label not in undeclared
            ),
            gone=gone_count(readings),
            without_person=tuple(
                SpeakerWithoutPerson(label, key_of(persons[label]), reason) for label in persons if label in undeclared
            ),
            unrecorded=unrecorded,
        )

    def track_transcripts(
        self, folder: Path, given: Mapping[str, GivenSpeaker], now: AwareDatetime
    ) -> TranscriptsRegistered:
        """
        Track each file below the folder, outside excluded, dot and ignored folders, as one transcript, by
        `track_transcript`. Its name is its path below the folder without its suffix. A file that is not UTF-8
        text, or that gives no name, is left out with the reason.
        """
        registered: list[TranscriptRegistered] = []
        left_out: list[LeftOutTranscript] = []
        for relative in walk_files(folder):
            match self.track_transcript(folder / relative, relative.with_suffix("").as_posix(), given, now):
                case TranscriptRegistered() as transcript:
                    registered.append(transcript)
                case Refused(problems=problems):
                    left_out.append(LeftOutTranscript(relative, "; ".join(problems)))
                case _ as unreachable:
                    assert_never(unreachable)
        return TranscriptsRegistered(tuple(registered), tuple(left_out))

    def map_connections(
        self, codebase: str | None, mapped: Sequence[MappedConnection], forget: Sequence[str], now: AwareDatetime
    ) -> ConnectionMap | Refused:
        """
        Add or replace the connections of one repo by identifier, and forget some. None: of every repo of the
        project. A system must be declared first, and the repo tracked. The empty identifier names the system of
        the repo, which only one repo has.
        """
        with self.writer.begin() as connection:
            declared = declared_keys(connection)
            repos = [item.key for item in read_tracked(connection, self.project) if item.key.startswith("codebase:")]
            problems = (
                *(
                    (f"{codebase} is not tracked in this project: track the repo first",)
                    if codebase is not None and codebase not in repos
                    else ()
                ),
                *(
                    f"{key} is not declared: track the source first"
                    for key in sorted({item.system for item in mapped if item.system not in declared})
                ),
                *(
                    ("a connection without an identifier is the system of one repo: give the repo",)
                    if codebase is None and any(not item.identifier for item in mapped)
                    else ()
                ),
            )
            if problems:
                return Refused(problems)
            before = read_connections(connection, self.project)
            forgotten = delete_connections(connection, self.project, codebase, forget) if forget else 0
            write_connections(connection, self.project, [replace(item, codebase=codebase) for item in mapped], now)
            after = read_connections(connection, self.project)
            changed = {
                repo: identifiers
                for repo in repos
                if (identifiers := changed_reach(connections_in(before, repo), connections_in(after, repo)))
            }
            outside = changed_reach(connections_in(before, None), connections_in(after, None))
            units, lines = self.refresh_reach(connection, changed, outside)
            return ConnectionMap(connections=tuple(after), forgotten=forgotten, units=units, lines=lines)

    def list_connections(self) -> list[MappedConnection]:
        with self.writer.begin() as connection:
            return read_connections(connection, self.project)

    def untrack(self, key: str, now: AwareDatetime) -> Untracked | Refused:
        """
        Remove its coverage in this project: only a tracked source has parts to list. Once no project tracks it,
        delete the open and failed tasks of its documents.
        """
        with self.writer.begin() as connection:
            if not untrack(connection, self.project, key, now):
                return Refused((f"{key} is not tracked",))
            write_coverage(connection, self.project, key, ())
            if key not in read_withdrawn_keys(connection):
                return Untracked(deleted_tasks=0)
            deleted = self.ledger.transaction(connection).delete_unfinished_below(list_document_folders(key))
        self.ended |= deleted > 0
        return Untracked(deleted_tasks=deleted)

    def list_tracked(self) -> TrackedList:
        """From the database alone."""
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            waiting = [found.document for found in tasks.unplanned(withdrawn_folders(connection))]

            def state_of(item: TrackedItem) -> TrackState:
                folders = list_document_folders(item.key)
                if tasks.has_open_tasks_below(folders):
                    return TrackState.building
                if any(document.startswith(f"{folder}/") for document in waiting for folder in folders):
                    return TrackState.waiting
                match item:
                    case TrackedItem(kind=SourceKind.catalog, catalog_path=None):
                        return TrackState.no_rows_file
                    case _ if any(documents_below(connection, folder) for folder in folders):
                        return TrackState.built
                    case _:
                        return TrackState.tracked

            return TrackedList(
                things=tuple(TrackedThing(item, state_of(item)) for item in read_tracked(connection, self.project)),
                concepts=tuple(read_concepts(connection)),
                claims=claim_counts(connection),
            )

    def select_tracked(self, keys: Sequence[str] | None) -> list[TrackedItem] | Refused:
        """All tracked, or the given keys."""
        with self.writer.begin() as connection:
            tracked = read_tracked(connection, self.project)
        if keys is None:
            return tracked
        unknown = sorted(set(keys) - {item.key for item in tracked})
        if unknown:
            return Refused(tuple(f"{key} is not tracked" for key in unknown))
        return [item for item in tracked if item.key in keys]

    def list_repo_files(self, key: str, folder: PurePosixPath | None) -> RepoFiles | Refused:
        """The files of a tracked repo, the excluded folders it skipped and its generated files. Reads file headers."""
        match self.select_tracked([key]):
            case Refused() as refused:
                return refused
            case [TrackedItem(root=Path() as root) as item]:
                return RepoFiles(item, list_files_below(root, folder, self.settings.generated_names))
            case _:
                return Refused((f"{key} is not a tracked repo",))

    def file_texts(
        self, key: str, folder: PurePosixPath | None, first: str, last: str, batch_tokens: int
    ) -> list[FileText] | Refused:
        """
        The whole text of the files of one batch of `file_summaries`: the files from `first` to `last` below the
        folder, in listing order, that have no summary or changed since it. A file larger than one batch gives its
        first lines that fit `batch_tokens`. Writes nothing.
        """
        match self.repo_root(key):
            case Refused() as refused:
                return refused
            case root:
                pass
        paths = [path.as_posix() for path in list_files_below(root, folder, self.settings.generated_names).files]
        missing = [path for path in (first, last) if path not in paths]
        if missing:
            return Refused(tuple(f"{path} is not a file of {key} below {folder or 'the root'}" for path in missing))
        start, end = paths.index(first), paths.index(last)
        if end < start:
            return Refused((f"{last} comes before {first}: pass the first and last file of one batch",))
        with self.writer.begin() as connection:
            stored = read_summaries(connection, key)
        budget_bytes = int(batch_tokens * self.settings.bytes_per_token)

        def read(relative: str) -> FileText | None:
            data = (root / relative).read_bytes()
            match text_of_bytes(data):
                case None:
                    return None
                case _ if relative in stored and stored[relative].digest == digest_of(data):
                    return None
                case text:
                    return FileText(relative, part_of_text(text, budget_bytes))

        return [found for relative in paths[start : end + 1] if (found := read(relative)) is not None]

    def repo_root(self, key: str) -> Path | Refused:
        match self.select_tracked([key]):
            case Refused() as refused:
                return refused
            case [TrackedItem(root=Path() as root)]:
                return root
            case _:
                return Refused((f"{key} is not a tracked repo",))

    def file_summaries(self, key: str, folder: PurePosixPath | None, batch_tokens: int) -> RepoSummaries | Refused:
        """
        The stored summaries of the files below a folder of a tracked repo, and the files to summarize: new, or
        changed since their summary, packed into batches of at most `batch_tokens` estimated tokens. Reads each
        file to compare its digest. Writes nothing.
        """
        match self.repo_root(key):
            case Refused() as refused:
                return refused
            case root:
                pass
        listing = list_files_below(root, folder, self.settings.generated_names)
        with self.writer.begin() as connection:
            stored = read_summaries(connection, key)
        contents = {path.as_posix(): (root / path).read_bytes() for path in listing.files}
        texts = {path: data for path, data in contents.items() if text_of_bytes(data) is not None}
        fresh = {
            path: stored[path].summary
            for path, data in texts.items()
            if path in stored and stored[path].digest == digest_of(data)
        }
        return RepoSummaries(
            summarized=tuple(fresh.items()),
            unsummarized=tuple(
                pack_batches(
                    [
                        (path, tokens_of(data, self.settings.bytes_per_token))
                        for path, data in texts.items()
                        if path not in fresh
                    ],
                    batch_tokens,
                )
            ),
            not_text=tuple(path for path in contents if path not in texts),
            skipped=listing.skipped,
            generated=listing.generated,
        )

    def record_summaries(
        self, key: str, summaries: Mapping[str, str], now: AwareDatetime
    ) -> SummariesRecorded | Refused:
        """
        Store the summary of each file with the digest of its content now, so that a later session reuses it
        until the file changes. A missing file, one outside the repo or one that is not text is not stored.
        """
        match self.repo_root(key):
            case Refused() as refused:
                return refused
            case root:
                pass
        resolved_root = root.resolve()
        paths = {relative: root / relative for relative in summaries}
        readable = {
            relative: path.read_bytes()
            for relative, path in paths.items()
            if path.is_file() and path.resolve().is_relative_to(resolved_root)
        }
        texts = {relative: data for relative, data in readable.items() if text_of_bytes(data) is not None}
        with self.writer.begin() as connection:
            write_summaries(
                connection,
                key,
                {
                    relative: StoredSummary(digest_of(data), summaries[relative].strip())
                    for relative, data in texts.items()
                },
                now,
            )
        return SummariesRecorded(len(texts), tuple(relative for relative in summaries if relative not in texts))

    def estimate(self, items: Sequence[TrackedItem]) -> list[SourceEstimate]:
        """
        Reads files, writes nothing. A repo without chosen files is not read. A document source counts its files as
        a repo does. A transcript counts its stored documents that wait to be extracted: a build reads no file of
        it. A system is left out: its rows file is imported whole, with no model.
        """
        with self.writer.begin() as connection:
            waiting = [found.document for found in self.ledger.transaction(connection).unplanned(())]
        estimates: list[SourceEstimate] = []
        for item in items:
            with self.writer.begin() as connection:
                seen = {found.document: found.revision for found in documents_below(connection, item.key)}
            match item:
                case TrackedItem(kind=SourceKind.transcript):
                    stored = StoredTranscript(sum(document.startswith(f"{item.key}/") for document in waiting))
                    estimates.append(SourceEstimate(item.key, stored))
                case TrackedItem(path=Path() as path):
                    match document_source_files(path):
                        case (folder, Survey() as survey):
                            files = count_files(folder, survey.files, item.key, seen)
                            estimates.append(SourceEstimate(item.key, files))
                        case None:
                            estimates.append(SourceEstimate(item.key, MissingDocuments(path)))
                        case _ as unreachable:
                            assert_never(unreachable)
                case TrackedItem(root=Path() as root, patterns=tuple() as patterns):
                    files = count_files(root, chosen_files(root, patterns), item.key, seen)
                    estimates.append(SourceEstimate(item.key, files))
                case TrackedItem(root=Path()):
                    estimates.append(SourceEstimate(item.key, NoPatterns()))
                case _:
                    pass
        return estimates

    def read_tracked(self, items: Sequence[TrackedItem], now: AwareDatetime) -> list[TrackedRead]:
        """
        Read each tracked item: the files of a repo that has patterns, the files of a document source, the rows
        file of a system that has one. Record what each read covered. Then read again each document of the item
        that a newer version of its reader reads.
        """
        done: list[TrackedRead] = []
        for item in items:
            outcome = self.read_item(item, now)
            again = self.read_again(list_document_folders(item.key), now)
            match outcome:
                case NoRowsFile() if not again:
                    pass
                case _:
                    done.append(TrackedRead(item.key, outcome, again))
        return done

    def read_item(self, item: TrackedItem, now: AwareDatetime) -> ItemOutcome:
        """Read one tracked item and record its coverage."""
        match item:
            case TrackedItem(kind=SourceKind.transcript):
                return ReadAtRegistration()
            case TrackedItem(path=Path() as path):
                return self.read_document_source(item.key, item.kind, path, now)
            case TrackedItem(root=Path() as root, patterns=None):
                if root.is_dir():
                    self.cover(item.key, surveyed_parts(item.key, survey_files(root), {}))
                return NoPatterns()
            case TrackedItem(root=Path() as root, patterns=tuple() as patterns):
                home = CodebaseRef(kind="codebase", codebase=parse_bare_name(item.key.removeprefix("codebase:")))
                match self.read_files(home, root, patterns, now, excluding=True):
                    case FilesRead(added=added, attempted=attempted):
                        self.cover(item.key, surveyed_parts(item.key, survey_files(root), attempted))
                        return added
                    case Refused() as refused:
                        return refused
                    case _ as unreachable:
                        assert_never(unreachable)
            case TrackedItem(catalog_path=Path() as rows_file):
                return self.read_rows_file(item.key, rows_file, now)
            case TrackedItem():
                return NoRowsFile()

    def read_rows_file(
        self, key: str, rows_file: Path, now: AwareDatetime
    ) -> CatalogImported | MissingRowsFile | Refused:
        """
        Import the rows file of a system and delete it. A missing file is a failed part only while the system has
        no rows document: an imported rows file is deleted, and its coverage stays until the next import.
        """
        rows_document = f"catalog/{key.removeprefix('system:')}/rows.jsonl"
        try:
            content = rows_file.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            with self.writer.begin() as connection:
                imported_before = seen_document(connection, rows_document) is not None
            if not imported_before:
                self.cover(key, [PartFailed(rows_document, FailReason.missing)])
            return MissingRowsFile(rows_file)
        outcome = self.import_catalog(content, now)
        match outcome:
            case CatalogImported():
                rows_file.unlink(missing_ok=True)
                with self.writer.begin() as connection:
                    definitions = documents_below(connection, f"catalog/{key.removeprefix('system:')}/definitions")
                    gone = document_revision("")
                    read = [rows_document, *(found.document for found in definitions if found.revision != gone)]
                    write_coverage(connection, self.project, key, [PartRead(document) for document in read])
            case Refused():
                self.cover(key, [PartFailed(rows_document, FailReason.refused)])
            case _:
                assert_never(outcome)
        return outcome

    def read_document_source(
        self, key: str, kind: str, path: Path, now: AwareDatetime
    ) -> SourcesAdded | MissingDocuments:
        """
        Read a file, or each file below a folder outside excluded, dot and ignored folders, as documents of the
        source's kind, named by the key, `/` and the path relative to the folder, or the file name.
        """
        match document_source_files(path):
            case (folder, Survey() as survey):
                pass
            case None:
                self.cover(key, [PartFailed(key, FailReason.missing)])
                return MissingDocuments(path)
            case _ as unreachable:
                assert_never(unreachable)
        attempted: dict[str, PartRead | PartFailed] = {}
        current: list[DocumentText] = []
        for relative in survey.files:
            document = f"{key}/{relative.as_posix()}"
            match read_file_text(document, folder / relative):
                case str() as text:
                    attempted[document] = PartRead(document)
                    current.append(self.agent_text(document, text, key, kind))
                case PartFailed() as failed:
                    attempted[document] = failed
                case _ as unreachable:
                    assert_never(unreachable)
        script = Script(kind="script", name="add-documents")
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            seen = {found.document: found for found in documents_below(connection, key)}
            readings = self.read_documents(connection, tasks, current, seen, script, now)
            write_coverage(connection, self.project, key, surveyed_parts(key, survey, attempted))
        return added_counts(attempted, gone_count(readings))

    def read_again(self, folders: Sequence[str], now: AwareDatetime) -> int:
        """
        Read again each document in the folders that a newer version of a reader reads, from its stored text: a
        catalog rows file is imported again, any other document gets a reading and its units wait for a plan.
        Returns the count of documents read again.
        """
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            gone = document_revision("")
            due = [
                found
                for folder in folders
                for found in documents_below(connection, folder)
                if found.revision != gone and due_readers(found.readers, self.readers.readers_of(found.reader))
            ]
            texts = {found.document: stored_text(connection, found.document, found.revision) for found in due}
            agent_read = [found for found in due if found.reader is Reader.agent]
            current = [
                DocumentText(
                    found.document,
                    texts[found.document],
                    found.about,
                    found.kind,
                    found.reader,
                    self.readers.readers_of(found.reader),
                )
                for found in agent_read
            ]
            script = Script(kind="script", name="read-again")
            readings = self.read_documents(
                connection, tasks, current, {found.document: found for found in agent_read}, script, now
            )
        for found in due:
            if found.reader is Reader.script:
                self.import_catalog(texts[found.document], now)
        return len(readings) + sum(found.reader is Reader.script for found in due)

    def cover(self, source: str, parts: Sequence[CoveredPart]) -> None:
        with self.writer.begin() as connection:
            write_coverage(connection, self.project, source, parts)

    def coverage(self, sources: Sequence[str] | None) -> list[SourceCoverage]:
        """The coverage of the tracked sources of the project at their latest read. Writes nothing."""
        with self.writer.begin() as connection:
            return read_coverage(connection, self.project, sources)

    def unread_sources(self) -> list[str]:
        """
        One problem for each tracked thing whose sources the atlas does not hold yet, with the step that reads them:
        a repo without chosen files, a repo with new or changed files, a source whose rows file is not imported.
        """

        def problem(item: TrackedItem) -> str | None:
            match item:
                case TrackedItem(root=Path(), patterns=None):
                    return f"{item.key}: its files are not chosen. Choose them, then call atlas_read_tracked."
                case TrackedItem(root=Path() as root) if not root.is_dir():
                    return f"{item.key}: {root} is not a directory. Track it again with its path, or untrack it."
                case TrackedItem(root=Path() as root, patterns=tuple() as patterns):
                    with self.writer.begin() as connection:
                        seen = {found.document: found.revision for found in documents_below(connection, item.key)}
                    count = count_files(root, chosen_files(root, patterns), item.key, seen)
                    if count.new or count.changed:
                        return (
                            f"{item.key}: {count.new} new and {count.changed} changed files are not read. "
                            "Call atlas_read_tracked."
                        )
                    return None
                case TrackedItem(catalog_path=Path() as rows_file) if rows_file.is_file():
                    return f"{item.key}: its rows file {rows_file} is not imported. Call atlas_read_tracked."
                case _:
                    return None

        with self.writer.begin() as connection:
            tracked = read_tracked(connection, self.project)
        return [found for item in tracked if (found := problem(item)) is not None]

    def find_concept_candidates(self, limit: int) -> ConceptCandidates:
        """Glossary-like files and common field words. Writes nothing."""
        with self.writer.begin() as connection:
            documents = list_glossary_documents(connection)
            tracked = read_tracked(connection, self.project)
            words = count_field_words(connection, limit)
        files = [
            str(item.root / relative)
            for item in tracked
            if item.root is not None and item.root.is_dir()
            for relative in walk_files(item.root)
            if is_glossary_like(relative.name)
        ]
        walked = tuple(f"{item.key}/" for item in tracked if item.root is not None)
        held = [document for document in documents if not document.startswith(walked)]
        return ConceptCandidates(files=tuple(dict.fromkeys((*files, *held))), words=tuple(words))

    def import_catalog(self, content: str, now: AwareDatetime) -> CatalogImported | Refused:
        """Import catalog rows."""
        match system_of_rows(content):
            case Refused() as refused:
                return refused
            case SystemRef() as system:
                pass
            case _ as unreachable:
                assert_never(unreachable)
        script = Script(kind="script", name="catalog-import")
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            declared = declared_keys(connection)
            rows = RowsFile(
                document=f"catalog/{system.system}/rows.jsonl", revision=document_revision(content), system=system
            )
            match parse_catalog(content, rows, declared, script, now):
                case Refused() as refused:
                    return refused
                case Imported() as imported:
                    pass
                case _ as unreachable:
                    assert_never(unreachable)
            current = [
                DocumentText(
                    rows.document,
                    content,
                    key_of(system),
                    SourceKind.catalog,
                    Reader.script,
                    self.readers.readers_of(Reader.script),
                ),
                *(
                    DocumentText(
                        definition_document(system, definition.subject),
                        f"{definition.text}\n",
                        key_of(definition.subject),
                        SourceKind.catalog,
                        Reader.agent,
                        self.readers.readers_of(Reader.agent),
                    )
                    for definition in imported.definitions
                ),
            ]
            seen = {seen.document: seen for seen in documents_below(connection, definitions_folder(system))}
            rows_seen = seen_document(connection, rows.document)
            if rows_seen is not None:
                seen[rows.document] = rows_seen
            readings = self.read_documents(connection, tasks, current, seen, script, now)
            # After the readings, so kept rows hold their statement.
            new_claims = not_held(imported.claims, claims_of_document(connection, rows.document), content)
            self.add(connection, claims=new_claims)
        return CatalogImported(claims=len(new_claims), definitions=len(imported.definitions), gone=gone_count(readings))

    def add_sources(
        self,
        home: SystemRef | CodebaseRef,
        root: Path,
        patterns: Sequence[str],
        now: AwareDatetime,
        *,
        excluding: bool = False,
    ) -> SourcesAdded | Refused:
        """Read files matching patterns. `excluding`: skip excluded directories."""
        match self.read_files(home, root, patterns, now, excluding=excluding):
            case FilesRead(added=added):
                return added
            case Refused() as refused:
                return refused
            case _ as unreachable:
                assert_never(unreachable)

    def read_files(
        self,
        home: SystemRef | CodebaseRef,
        root: Path,
        patterns: Sequence[str],
        now: AwareDatetime,
        *,
        excluding: bool,
    ) -> FilesRead | Refused:
        """Read files matching patterns, and say for each file that it read or why it failed."""
        if not root.is_dir():
            return Refused((f"{root} is not a directory",))
        home_key = key_of(home)
        texts: dict[str, str] = {}
        found: dict[str, list[str]] = {}
        attempted: dict[str, PartRead | PartFailed] = {}
        for pattern in patterns:
            found[pattern] = []
            for path in files_below(root, pattern, excluding=excluding):
                document = f"{home_key}/{path.relative_to(root).as_posix()}"
                match read_file_text(document, path):
                    case str() as text:
                        attempted[document] = PartRead(document)
                        texts[document] = text
                        found[pattern].append(document)
                    case PartFailed() as failed:
                        attempted[document] = failed
                    case _ as unreachable:
                        assert_never(unreachable)
        script = Script(kind="script", name="add-sources")
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            if home_key not in declared_keys(connection):
                return Refused((f"{home_key} is not declared",))
            if home_key in codebases_of_others(connection, self.project):
                return Refused((f"{home_key} belongs to another project",))
            covered = tasks.earlier_matches(home_key, found) | texts.keys()
            seen = {seen.document: seen for seen in documents_below(connection, home_key) if seen.document in covered}
            current = [
                self.agent_text(document, text, home_key, kind_of_repo_file(document))
                for document, text in texts.items()
            ]
            readings = self.read_documents(connection, tasks, current, seen, script, now)
        return FilesRead(added_counts(attempted, gone_count(readings)), attempted)

    def add_datasets(self, system: SystemRef, now: AwareDatetime) -> DatasetsAdded | Refused:
        """Render datasets."""
        script = Script(kind="script", name="add-datasets")
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            system_key = key_of(system)
            if system_key not in declared_keys(connection):
                return Refused((f"{system_key} is not declared",))
            texts = {
                key: "\n".join(dataset_lines(describe_dataset(connection, key))) + "\n"
                for key in dataset_keys(connection, system_key)
            }
            seen = {seen.document: seen for seen in documents_below(connection, f"dataset:{system.system}")}
            readers = self.readers.readers_of(Reader.agent)
            current = [
                DocumentText(key, text, key, SourceKind.rendering, Reader.agent, readers) for key, text in texts.items()
            ]
            readings = self.read_documents(connection, tasks, current, seen, script, now)
        return DatasetsAdded(datasets=len(texts), gone=gone_count(readings))

    def infer(self, now: AwareDatetime) -> Inferred:
        """
        State the joins that the names of fields, the indexes named as foreign keys and the primary keys show. Then,
        with those joins stored, state the joins that fields of the same name take (`same_name_joins`). State the
        merges that exact rules show (`same_as_by_rules`). A claim that an earlier run stated and that follows again
        is restated; one that no longer follows, while its basis
        is in force, is withdrawn. Withdraw each inferred gap whose subject is no longer where a trace stops. Then
        state each container on the key path of an element in force that no claim in force declares. A path
        container claim is never withdrawn here.
        """
        script = Script(kind="script", name="infer")
        same_name = Script(kind="script", name="same-name")
        same_as = Script(kind="script", name="same-as")
        with self.writer.begin() as connection:
            by_keys = self.state_run(
                connection, script, exact_joins(exact_facts(connection, self.project), script, now)
            )
            by_names = self.state_run(
                connection, same_name, same_name_joins(exact_facts(connection, self.project), same_name, now)
            )
            merges = self.state_run(
                connection, same_as, same_as_by_rules(merge_facts(connection, self.project), same_as, now)
            )
            gaps = inferred_gaps_off_the_trace(connection, self.project)
            self.add(connection, withdrawn=gaps)
            producer = Script(kind="script", name="containers")
            stated = {
                key_of(container): claim
                for container, witness in missing_containers(connection, self.project, producer)
                if (claim := container_claim(container, witness, producer, now)) is not None
            }
            self.add(connection, claims=list(stated.values()))
            containers = list(stated)
        joins = RunCounts(
            added=by_keys.added + by_names.added,
            restated=by_keys.restated + by_names.restated,
            withdrawn=by_keys.withdrawn + by_names.withdrawn,
        )
        return Inferred(joins=joins, merges=merges, gaps_withdrawn=len(gaps), containers=tuple(containers))

    def state_run(self, connection: Connection, script: Script, derived: Sequence[Claim]) -> RunCounts:
        """
        Store the claims that a run of the script derived. A claim of an earlier run of the script that the run
        derives again is restated, unless a person rejected it: a claim that a run withdrew comes back so. One in
        force that the run no longer derives, while its basis is in force, is withdrawn. A claim out of force is not
        withdrawn again, so a later run neither counts nor marks it.
        """
        held = inferred_on_basis_in_force(connection, self.project, script.name)
        states = basis_states(connection, self.project, held)
        derived_ids = {claim.id for claim in derived}
        restated = sorted(claim for claim in held & derived_ids if states.get(claim) is not State.rejected)
        withdrawn = sorted(claim for claim in held - derived_ids if claim in states and states[claim].in_force)
        stored = held_claim_ids(connection, derived_ids)
        new_claims = [claim for claim in derived if claim.id not in stored]
        self.add(connection, claims=new_claims, restated=restated, withdrawn=withdrawn)
        return RunCounts(added=len(new_claims), restated=len(restated), withdrawn=len(withdrawn))

    def concept_texts(self, concept: ConceptRef) -> tuple[str, ...] | Refused:
        """The concept's names, then its definition: the texts to search for it."""
        key = key_of(concept)
        with self.writer.begin() as connection:
            if key not in declared_keys(connection):
                return Refused((f"{key} is not declared",))
            names = read_concept_names(connection, key)
            definition = read_concept_definitions(connection, [key]).get(key)
        texts: list[str] = [*names, *([definition] if definition else [])]
        return tuple(dict.fromkeys(texts))

    def link_candidates(
        self, concept: ConceptRef, meaning_keys: Sequence[str], named: Sequence[str] = ()
    ) -> LinkSearch | Refused:
        """
        Processed documents the user named, that name the concept, or that render a dataset or field a meaning
        search matched; with where the search looked.
        """
        key = key_of(concept)
        with self.writer.begin() as connection:
            if key not in declared_keys(connection):
                return Refused((f"{key} is not declared",))
            return find_link_candidates(
                read_processed_documents(connection),
                read_concept_names(connection, key),
                read_rendering_names(connection, meaning_keys),
                self.settings.link_lines,
                named,
            )

    def relink(self, concept: ConceptRef, documents: Sequence[str]) -> Relinked | Refused:
        """Open the done extract units of the documents again, in a batch named after the concept."""
        key = key_of(concept)
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            processed = {found.document: found for found in read_processed_documents(connection)}
            problems = [
                *([f"{key} is not declared"] if key not in declared_keys(connection) else []),
                *([f"batch {key} has open tasks: finish it first"] if key in tasks.open_batches() else []),
                *(
                    f"{document} has no done extract unit on its latest revision"
                    for document in dict.fromkeys(documents)
                    if document not in processed
                ),
            ]
            if problems:
                return Refused(tuple(problems))
            listed = list(dict.fromkeys(documents))
            units, lines = tasks.reopen(listed, key)
        return Relinked(batch=key, documents=len(listed), units=units, lines=lines)

    def unplanned(self) -> list[Unplanned]:
        with self.writer.begin() as connection:
            return self.ledger.transaction(connection).unplanned(withdrawn_folders(connection))

    def survey(self, codebase: CodebaseRef) -> SourceSurvey | Refused:
        """
        The survey of a tracked codebase of the project, also before its first read. Reads files, writes nothing.
        Refused for a codebase that the project does not track.
        """
        key = key_of(codebase)
        with self.writer.begin() as connection:
            repos = {
                item.key: item
                for item in read_tracked(connection, self.project)
                if item.kind == SourceKind.code and item.root is not None
            }
            if key not in repos:
                return Refused((f"{key} is not a tracked repo of this project: atlas_tracked lists them",))
            return survey_of(
                read_picture(connection, key),
                self.repo_texts(connection, repos[key]),
                {path: stored.summary for path, stored in read_summaries(connection, key).items()},
                names_of(connection, datasets_declared_outside(connection, key)),
                names_of(connection, declared_concepts(connection)),
                {other: self.repo_texts(connection, item) for other, item in repos.items() if other != key},
            )

    def repo_texts(self, connection: Connection, item: TrackedItem) -> dict[str, str]:
        """
        By its path below the root, the text of each tracked file of a repo: its chosen files, or before a choice the
        files that its listing gives. The stored text where the store holds the file, else the text on disk.
        """
        if item.root is None:
            return {}
        stored = stored_texts(connection, item.key)
        paths = (
            list_files_below(item.root, None, self.settings.generated_names).files
            if item.patterns is None
            else chosen_files(item.root, item.patterns)
        )
        texts = {
            path.as_posix(): stored[path.as_posix()] if path.as_posix() in stored else text_of_file(item.root / path)
            for path in sorted(set(paths))
        }
        return {path: text for path, text in texts.items() if text is not None}

    def parts_of(self, documents: Iterable[str]) -> dict[str, str | None]:
        """By each document that is a file of a tracked codebase, the key of its part, or None when no part holds it."""
        with self.writer.begin() as connection:
            return self.parts_in(connection, documents)

    def parts_in(self, connection: Connection, documents: Iterable[str]) -> dict[str, str | None]:
        pictures = [
            read_picture(connection, item.key)
            for item in read_tracked(connection, self.project)
            if item.kind == SourceKind.code
        ]
        return {
            document: None if context.part is None else context.part.key
            for document in documents
            for picture in pictures
            if (context := picture.context_of(document)) is not None
        }

    def plan(self, batches: Sequence[Batch]) -> Planned | Refused:
        """Extract tasks for the planner's batches. Refused while a tracked thing has sources that are not read."""
        unread = self.unread_sources()
        if unread:
            return Refused(tuple(unread))
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            unplanned = {found.document: found for found in tasks.unplanned(withdrawn_folders(connection))}
            problems = plan_problems(
                batches,
                unplanned,
                sum(part is None for part in self.parts_in(connection, unplanned).values()),
                tasks.open_batches(),
                budget=self.settings.run_budget_lines,
                extract_open=tasks.has_open_extracts(),
            )
            if problems:
                return Refused(tuple(problems))
            count = tasks.plan_extracts(
                PlannedUnit(
                    Window(piece.document, unplanned[piece.document].revision, piece.first_line, piece.last_line),
                    batch.name,
                    position,
                )
                for batch in batches
                for position, piece in enumerate(batch.slices, start=1)
            )
        return Planned(tasks=count, batches=len(batches))

    def plan_reviews(self) -> ReviewsPlanned:
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            read: dict[str, str | None] = {}
            latest_units: dict[str, tuple[SourceUnit, ...]] = {}
            windows: list[Window] = []
            unplaced = 0
            for claim in unverified_by_models(connection):
                match claim.evidence:
                    case Passage() as passage:
                        pass
                    case Report() | Inference():
                        raise ValueError(f"{claim.id} has no passage, but only passage claims are reviewed")
                    case _:
                        assert_never(claim.evidence)
                if passage.document not in read:
                    read[passage.document] = latest_revision(connection, passage.document)
                latest = read[passage.document]
                if latest is None or latest == passage.revision:
                    windows.append(Window(passage.document, passage.revision, passage.first_line, passage.last_line))
                    continue
                if passage.document not in latest_units:
                    latest_units[passage.document] = tasks.extract_units(passage.document, latest)
                holding = holding_unit(claim, latest_units[passage.document])
                if holding is None:
                    unplaced += 1
                else:
                    windows.append(holding.window)
            planned = tasks.plan_reviews(dict.fromkeys(windows))
            return ReviewsPlanned(planned.new_tasks, planned.unknown_units + unplaced)

    def reset_build(self) -> BuildReset:
        """
        Delete every task on the documents of what this project tracks, with relink batches and pending reviews,
        the claims that agents extracted from passages, the verdicts of agents and the stored file summaries of the
        tracked repos. Keeps documents, readings, tracking and the declarations of people and scripts. Concept
        matches and link candidates are read from claims, so they follow. Every document of those tasks waits for a
        plan again.
        """
        with self.writer.begin() as connection:
            if self.before is None:
                self.before = read_database_stamp(connection)
            tracked = read_tracked(connection, self.project)
            folders = [folder for item in tracked for folder in list_document_folders(item.key)]
            deleted_tasks = self.ledger.transaction(connection).delete_tasks_below(folders)
            removed = remove_extracted_claims(connection, self.project)
            summaries = delete_summaries(connection, [item.key for item in tracked if item.key.startswith("codebase:")])
        self.ended = True
        return BuildReset(tasks=deleted_tasks, claims=removed.claims, verdicts=removed.verdicts, summaries=summaries)

    def requeue_failed(self, task_ids: Sequence[TaskId] = ()) -> int:
        """
        Failed tasks on what this project tracks wait again, with fresh attempts and their retry. Keeps every claim,
        done task and refusal record. `task_ids`: only these; empty means every failed task. Returns the count.
        """
        with self.writer.begin() as connection:
            tracked = read_tracked(connection, self.project)
            folders = [folder for item in tracked for folder in list_document_folders(item.key)]
            return self.ledger.transaction(connection).requeue_failed(folders, task_ids)

    def build_running(self) -> bool:
        """A task is open."""
        with self.writer.begin() as connection:
            return self.ledger.transaction(connection).has_open_tasks()

    def progress(self) -> AtlasProgress:
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            return AtlasProgress(tasks=tasks.progress(), claims=claim_counts(connection))

    def record_build(self, now: AwareDatetime) -> BuildFacts:
        """
        The window of a report of a build at `now`, and what it shows. A new window is written when the project has
        no build yet, or when a claim or a verdict of the project was recorded after the latest window. Else the
        latest window stands and nothing is written.
        """
        with self.writer.begin() as connection:
            latest = read_latest_build(connection, self.project)
            changed = latest is not None and recorded_after(connection, self.project, latest.until)
            window = window_of_call(latest, now, changed=changed)
            if window != latest:
                write_build(connection, self.project, window)
            return read_build_facts(connection, self.project, window)

    def claim_task(self, kind: TaskKind, batch: str, worker: Agent, now: AwareDatetime) -> Assignment | None:
        """
        Claim the batch's next task with its known things. A worker that holds a claimed task of the kind and batch
        gets that task again, with its lease and its known things, and no second task.
        """
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            held = tasks.held_by(kind, batch, worker, now)
            claimed = held if held is not None else tasks.claim_next(kind, batch, worker, now)
            if claimed is None:
                return None
            limit = self.settings.listed_keys
            match claimed.kind:
                case TaskKind.review:
                    in_unit = processes_and_rules_declared_by(
                        connection, [found.claim.id for found in claims_of_unit(connection, tasks, claimed.unit)]
                    )
                case TaskKind.extract | TaskKind.infer:
                    in_unit = []
                case _:
                    assert_never(claimed.kind)
            inference = inference_context(connection, claimed.about) if claimed.kind is TaskKind.infer else None
            # A relink batch is named after its concept.
            relinked = [batch] if batch.startswith("concept:") and batch in declared_keys(connection) else []
            in_unit = list(dict.fromkeys([*relinked, *in_unit]))
            first = in_unit[:limit]
            named = things_named_in(connection, claimed.unit.text, limit - len(first))
            # A rendering already shows its own fields and rules.
            rendering = claimed.unit.document == claimed.about
            datasets = tuple(dataset for dataset in named.datasets if not rendering or dataset.key != claimed.about)
            listed = list(dict.fromkeys((*first, *named.things)))
            room = limit - len(first) - len(named.things) - sum(1 + len(dataset.fields) for dataset in datasets)
            # A rendering lists every concept.
            kinds = ("system:", "codebase:", "concept:") if rendering else ("system:", "codebase:")
            general = [key for key in sorted(declared_keys(connection)) if key.startswith(kinds) and key not in listed]
            tracked = read_tracked(connection, self.project)
            repo = next((item.key for item in tracked if claimed.unit.document.startswith(f"{item.key}/")), None)
            connections = tuple(connections_in(read_connections(connection, self.project), repo).values())
            scopes = tuple((item.key, item.scopes) for item in tracked if item.scopes)
            open_names = tuple(open_names_held(connection))
            context = (
                None
                if repo is None or not repo.startswith("codebase:")
                else read_picture(connection, repo).context_of(claimed.unit.document)
            )
            answers_each_field = (
                claimed.kind is TaskKind.extract
                and document_kind(connection, claimed.unit.document, claimed.unit.revision) == SourceKind.rendering
            )
        return Assignment(
            task=claimed,
            declared=(*listed, *general[:room]),
            datasets=datasets,
            left_out=len(in_unit) - len(first) + named.left_out + len(general[room:]),
            answers_each_field=answers_each_field,
            connections=connections,
            scopes=scopes,
            open_names=open_names,
            inference=inference,
            again=held is not None,
            context=context,
        )

    def submit_findings(
        self,
        lease: LeaseId,
        findings: Sequence[Finding],
        now: AwareDatetime,
        lines_without_concept: Sequence[int] = (),
    ) -> Extracted | Reviewed | FindingsRefused | WrongTask | EndedLease:
        """
        Extract ends. Review compares. `lines_without_concept`: the field lines of a rendering whose fields store no
        declared concept.
        """
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match task_of_lease(tasks, lease):
                case ClaimedTask(kind=TaskKind.infer) as task:
                    return WrongTask(lease, task)
                case ClaimedTask() as task:
                    return self.take_findings(
                        connection, tasks, task, dict(enumerate(findings)), lines_without_concept, (), 0, now
                    )
                case EndedLease() as ended:
                    return ended
                case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | SupersededTask() | None as other:
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)

    def store_findings(
        self, connection: Connection, task: ClaimedTask, findings: Mapping[int, Finding], now: AwareDatetime
    ) -> StoredFindings:
        """
        Check the findings. An extract task adds the claims of the accepted ones that the atlas does not hold, and
        states the containers on the key paths of the elements that they declare.
        """
        held_claims: list[Claim] = []
        match task.kind:
            case TaskKind.review:
                for earlier in task.accepted:
                    match earlier:
                        case Claim():
                            held_claims.append(earlier)
                        case UnrecognizedFinding():
                            pass
                        case _:
                            assert_never(earlier)
            case TaskKind.extract | TaskKind.infer:
                pass
            case _:
                assert_never(task.kind)
        grounding = grounding_of(connection, self.project, list(findings.values()), task.unit, held_claims)
        checked = accept_extraction(findings, task.unit, grounding, task.worker, now)
        not_yet = not_held(checked.claims, claims_of_document(connection, task.unit.document), task.unit.text)
        held = len(checked.claims) - len(not_yet)
        match task.kind:
            case TaskKind.extract:
                self.add(connection, claims=not_yet)
                self.name_speakers(connection, checked, task.worker, now)
                self.assume_connections(connection, checked, task.unit.document)
                notes = self.state_containers(connection, checked.claims, task.unit.document, now)
                return StoredFindings(checked, not_yet, held, notes)
            case TaskKind.review:
                return StoredFindings(checked, (), held, ())
            case TaskKind.infer:
                raise ValueError(f"task {task.id} is an infer task; it takes inferences, not findings")
            case _:
                assert_never(task.kind)

    def name_speakers(self, connection: Connection, checked: Checked, worker: Agent, now: AwareDatetime) -> None:
        """
        Record the speaker of each accepted claim whose finding named one and that the store holds: the person
        whom its label names. A label that names no declared person declares one, with the label as its name, by
        the worker, with the passage of the first such claim as evidence. A label whose own person a person
        rejected leaves the claim as it was. A finding without a speaker leaves the row of its claim as it was.
        """
        named = [
            (claim, label) for claim, label in zip(checked.claims, checked.speakers, strict=True) if label is not None
        ]
        if not named:
            return
        stored = held_claim_ids(connection, [claim.id for claim, _ in named])
        names = person_names(connection)
        rejected = rejected_persons(connection)
        declarations: dict[str, Claim] = {}
        speakers: dict[str, str] = {}
        for claim, label in named:
            if claim.id not in stored:
                continue
            match person_of_label(label, names, rejected):
                case DeclaredSpeaker(person=person):
                    speakers[claim.id] = person
                case NewSpeaker(person=person, label=written):
                    declaration = PersonDeclaration(kind="person", ref=person, name=written)
                    declarations.setdefault(key_of(person), Claim.record(declaration, claim.evidence, worker, now))
                    speakers[claim.id] = key_of(person)
                case RejectedSpeaker():
                    pass
                case _ as unreachable:
                    assert_never(unreachable)
        self.add(connection, claims=list(declarations.values()))
        write_speakers(connection, speakers)

    def state_containers(
        self, connection: Connection, accepted: Sequence[Claim], document: str, now: AwareDatetime
    ) -> tuple[str, ...]:
        """
        State each container on the key path of an element that an accepted claim declares, when no claim in force
        declares the container. A claim that the atlas held under another id stands for the accepted claim with its
        statement. Returns the one note that names the containers that the submission stated.
        """
        declaring = [claim for claim in accepted if declared_by(claim.statement) is not None]
        if not declaring:
            return ()
        in_force = [found.claim for found in claims_of_document(connection, document) if found.state.in_force]
        by_id = {claim.id: claim for claim in in_force}
        by_statement: dict[str, Claim] = {}
        for claim in in_force:
            by_statement.setdefault(comparison_key(claim.statement), claim)
        elements = [
            element
            for claim in declaring
            if (element := by_id.get(claim.id) or by_statement.get(comparison_key(claim.statement))) is not None
        ]
        stated = self.add_containers(connection, elements, now)
        match stated:
            case []:
                return ()
            case [container]:
                each = f"{container}, so the atlas stated it"
            case _:
                each = f"{', '.join(stated)}, so the atlas stated each"
        return (
            f"note: no claim declared {each} as an inferred claim that rests on the declaration of this submission "
            "with the smallest key that holds it on its path.",
        )

    def add_containers(self, connection: Connection, elements: Sequence[Claim], now: AwareDatetime) -> list[str]:
        """
        Add a path container claim for each container on the key path of an element of `elements` that no claim in
        force declares and whose path container claim a person did not reject. A claim that the store holds already
        is not added again. Returns the key of each container
        of an added claim.
        """
        keys = {
            key_of(container)
            for element in elements
            if (declared := declared_by(element.statement)) is not None
            for container in path_containers(declared)
        }
        producer = Script(kind="script", name="containers")
        stated = stated_containers(elements, settled_containers(connection, keys, producer), producer, now)
        stored = held_claim_ids(connection, [claim.id for claim in stated.values()])
        new_claims = {key: claim for key, claim in stated.items() if claim.id not in stored}
        self.add(connection, claims=list(new_claims.values()))
        return list(new_claims)

    def take_findings(
        self,
        connection: Connection,
        tasks: LedgerTransaction,
        task: ClaimedTask,
        findings: Mapping[int, Finding],
        lines_without_concept: Sequence[int],
        unparsed: tuple[str, ...],
        unparsable: int,
        now: AwareDatetime,
    ) -> Extracted | Reviewed | FindingsRefused:
        """
        Keep good findings. A refusal costs an attempt. A field line of a rendering without an answer refuses the
        submission as a refused finding does.
        """
        stored = self.store_findings(connection, task, findings, now)
        answers = self.field_answers(connection, task, stored.checked, lines_without_concept)
        return self.settle_findings(connection, tasks, task, stored, (*unparsed, *answers), unparsable, now)

    def field_answers(
        self, connection: Connection, task: ClaimedTask, checked: Checked, lines_without_concept: Sequence[int]
    ) -> tuple[str, ...]:
        """
        The problems of the answers for the field lines. An extract task of a dataset rendering needs an answer for
        each field line of its unit. A review task of a rendering needs none. Only a rendering takes
        `lines_without_concept`. The fields of the lines are the fields that the rendering renders.
        """
        rendering = document_kind(connection, task.unit.document, task.unit.revision) == SourceKind.rendering
        match task.kind, rendering:
            case TaskKind.extract, True:
                lines = field_lines(describe_dataset(connection, task.about), task.unit.lines, task.unit.first_line)
                rendered = RenderedFields(lines=lines, meant=assets_with_meaning(connection, lines.values()))
                return field_answer_problems(rendered, checked.claims, lines_without_concept)
            case TaskKind.review, True:
                return ()
            case TaskKind.extract | TaskKind.review, False:
                return (
                    ("lines_without_concept: only a unit of a dataset rendering takes it, so leave it out",)
                    if lines_without_concept
                    else ()
                )
            case TaskKind.infer, _:
                raise ValueError(f"task {task.id} is an infer task; it takes inferences, not findings")
            case _ as unreachable:
                assert_never(unreachable)

    def settle_findings(
        self,
        connection: Connection,
        tasks: LedgerTransaction,
        task: ClaimedTask,
        stored: StoredFindings,
        unparsed: tuple[str, ...],
        unparsable: int,
        now: AwareDatetime,
    ) -> Extracted | Reviewed | FindingsRefused:
        """
        Refuse the findings with problems at the cost of an attempt, or end the task with the stored findings: done
        or waiting for judgments.
        """
        checked = stored.checked
        problems = (*unparsed, *checked.problems)
        new_claims = stored.new_claims
        accepted = (*(claim for claim in task.accepted if isinstance(claim, Claim)), *checked.claims)
        if problems and (task.attempts + 1 < self.settings.max_attempts or not accepted):
            return self.refuse_findings(
                tasks, task, problems, checked.claims, (*stored.checked.notes, *stored.notes), stored.held
            )
        dropped = len(checked.refused) + unparsable if problems else 0
        dropped_lines = (f"{dropped} findings were dropped when the attempts ran out", *problems) if problems else ()
        match task.kind:
            case TaskKind.extract:
                tasks.complete(task, dropped_lines)
                self.ended = True
                return Extracted(
                    claims=len(new_claims),
                    held=stored.held,
                    dropped=dropped,
                    notes=(*stored.checked.notes, *stored.notes),
                )
            case TaskKind.review:
                comparison = compare_extractions(
                    [found for found in claims_of_unit(connection, tasks, task.unit) if reviewed_by_model(found)],
                    claims_of_document(connection, task.unit.document),
                    task.unit.text,
                    Accepted(tuple({claim.id: claim for claim in accepted}.values())),
                    task.worker,
                    now,
                )
                self.add(connection, claims=comparison.new_claims, verdicts=comparison.upheld)
                self.name_speakers(connection, checked, task.worker, now)
                self.assume_connections(connection, checked, task.unit.document)
                stated = self.state_containers(connection, accepted, task.unit.document, now)
                if comparison.to_judge:
                    tasks.start_judging(task, tuple(claim.id for claim in comparison.to_judge), now, dropped_lines)
                else:
                    tasks.complete(task, dropped_lines)
                    self.ended = True
                held = len({claim.id for claim in accepted}) - len(comparison.new_claims)
                return Reviewed(comparison, held=held, dropped=dropped, notes=(*checked.notes, *stated))
            case TaskKind.infer:
                raise ValueError(f"task {task.id} is an infer task; it takes inferences, not findings")
            case _:
                assert_never(task.kind)

    def refuse_findings(
        self,
        tasks: LedgerTransaction,
        task: ClaimedTask,
        problems: tuple[str, ...],
        accepted: Sequence[Claim],
        notes: tuple[str, ...],
        held: int,
    ) -> FindingsRefused:
        """
        Record the refusal and the claims accepted beside it. The last attempt fails the task. `notes`: what the
        boundary changed in the accepted findings, and the containers that the atlas stated. `held`: the accepted
        findings whose statements the atlas held already.
        """
        match tasks.refuse(task, problems, accepted):
            case ClaimedTask(attempts=attempts):
                left = self.settings.max_attempts - attempts
            case FailedTask():
                left = 0
                self.ended = True
            case JudgingTask() as other:
                raise ValueError(f"task {other.id} was refused findings but reads as judging")
            case _ as unreachable:
                assert_never(unreachable)
        return FindingsRefused(accepted=len(accepted), problems=problems, attempts_left=left, notes=notes, held=held)

    def submit_inferences(
        self, lease: LeaseId, findings: Sequence[InferredFinding], now: AwareDatetime
    ) -> Extracted | FindingsRefused | WrongTask | EndedLease:
        """
        Take the inferred findings of an infer task. A finding that names a claim that the project does not hold,
        or holds out of force, is refused. An accepted finding that the atlas already holds is stated again.
        """
        return self.inferences_of_lease(lease, dict(enumerate(findings)), (), 0, now)

    def refuse_inferences(
        self,
        lease: LeaseId,
        problems: tuple[str, ...],
        parsed: Mapping[int, InferredFinding],
        unparsable: int,
        now: AwareDatetime,
    ) -> Extracted | FindingsRefused | WrongTask | EndedLease:
        """Arguments that do not parse. Takes the findings that parse. Costs an attempt."""
        return self.inferences_of_lease(lease, parsed, problems, unparsable, now)

    def inferences_of_lease(
        self,
        lease: LeaseId,
        findings: Mapping[int, InferredFinding],
        unparsed: tuple[str, ...],
        unparsable: int,
        now: AwareDatetime,
    ) -> Extracted | FindingsRefused | WrongTask | EndedLease:
        """
        Keep the good findings of an infer task. A refusal costs an attempt. When the task ends as done, each
        inferred claim that an earlier infer task of the dataset stated and this task did not state is withdrawn.
        """
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match task_of_lease(tasks, lease):
                case ClaimedTask(kind=TaskKind.infer) as task:
                    pass
                case EndedLease() as ended:
                    return ended
                case (
                    PendingTask()
                    | ClaimedTask()
                    | JudgingTask()
                    | DoneTask()
                    | FailedTask()
                    | SupersededTask()
                    | None as other
                ):
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)
            named = {claim_id for finding in findings.values() for claim_id in finding.rests_on}
            checked = accept_inferences(
                findings,
                basis_states(connection, self.project, named),
                stated_by_infer_runs(connection, task.about),
                inferred_gaps_about(connection, self.project, [finding.statement for finding in findings.values()]),
                task.worker,
                now,
            )
            held = held_claim_ids(connection, [claim.id for claim in checked.claims])
            # Two findings can give one claim, such as two equal gaps: the claim is new once, and each other finding
            # that gives it counts with the findings that the store holds already.
            new_claims = list({claim.id: claim for claim in checked.claims if claim.id not in held}.values())
            held_findings = len(checked.claims) - len(new_claims)
            self.add(connection, claims=new_claims, restated=sorted(held))
            record_inferred_in(connection, lease, task.about, [claim.id for claim in checked.claims])
            problems = (*unparsed, *checked.problems)
            accepted = (*task.accepted, *checked.claims)
            if problems and (task.attempts + 1 < self.settings.max_attempts or not accepted):
                return self.refuse_findings(tasks, task, problems, checked.claims, (), held_findings)
            dropped = len(checked.refused) + unparsable if problems else 0
            tasks.complete(
                task, (f"{dropped} findings were dropped when the attempts ran out", *problems) if problems else ()
            )
            self.add(connection, withdrawn=replaced_inferences(connection, lease, task.about))
            self.ended = True
            return Extracted(claims=len(new_claims), held=held_findings, dropped=dropped)

    def plan_inference(self) -> Planned:
        """
        An infer task on each dataset rendering at its latest revision that has none, or whose task a newer reading
        ended. The tasks of the datasets of one namespace, or of one system outside namespaces, form one batch.
        """
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            batches: dict[str, list[PlannedUnit]] = {}
            for seen in seen_renderings(connection):
                match parse_key(seen.document):
                    case DatasetRef() as dataset:
                        pass
                    case _:
                        raise ValueError(f"the rendering {seen.document} is not of a dataset")
                namespace = dataset.namespace
                batch = key_of(dataset.container if namespace is None else namespace)
                lines = len(stored_text(connection, seen.document, seen.revision).splitlines())
                planned = batches.setdefault(batch, [])
                window = Window(seen.document, seen.revision, 1, max(lines, 1))
                planned.append(PlannedUnit(window, batch, len(planned) + 1))
            counts = {
                batch: tasks.plan_inferences(planned, self.readers.reasoner) for batch, planned in batches.items()
            }
        return Planned(tasks=sum(counts.values()), batches=sum(1 for count in counts.values() if count))

    def submit_judgments(
        self, lease: LeaseId, judgments: Sequence[Judgment], now: AwareDatetime
    ) -> JudgmentsRecorded | Refusal | WrongTask | EndedLease:
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match task_of_lease(tasks, lease):
                case JudgingTask() as task:
                    pass
                case EndedLease() as ended:
                    return ended
                case PendingTask() | ClaimedTask() | DoneTask() | FailedTask() | SupersededTask() | None as other:
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)
            # By listed ids: a claim can leave the unit while the task waits.
            listed = claims_with_ids(connection, task.to_judge)
            missing = [claim_id for claim_id in task.to_judge if claim_id not in listed]
            if missing:
                raise LookupError(
                    f"task {task.id} lists claims that the connection does not hold: {', '.join(missing)}"
                )
            result = accept_judgments(
                judgments,
                [listed[claim_id].claim for claim_id in task.to_judge],
                {found.claim.id for found in claims_of_unit(connection, tasks, task.unit)} | listed.keys(),
                task.worker,
                now,
            )
            match result:
                case Refused(problems=problems):
                    return self.refusal(tasks, task, problems)
                case Judged(verdicts=verdicts):
                    self.add(connection, verdicts=verdicts)
                    tasks.complete(task)
                    self.ended = True
                    return JudgmentsRecorded(verdicts=len(verdicts))
                case _:
                    assert_never(result)

    def record_verdicts(self, judgments: Sequence[Judgment], person: Person, now: AwareDatetime) -> Judged | Refused:
        """A person's verdicts."""
        with self.writer.begin() as connection:
            result = record_verdicts(judgments, held_claim_ids(connection, named_claims(judgments)), person, now)
            match result:
                case Judged(verdicts=verdicts):
                    self.add(connection, verdicts=verdicts)
                case Refused():
                    pass
                case _:
                    assert_never(result)
        return result

    def record_matches(
        self, judgments: Sequence[MatchJudgment], producer: Agent, now: AwareDatetime
    ) -> Accepted | Refused:
        """
        The matcher's judgments of pairs of declared concepts, each as an inferred concept relation that rests on
        the declaration of each concept. One problem refuses the whole input. No infer task states such a claim, so
        no run withdraws it: its state follows its basis.
        """
        keys = sorted({key_of(ref) for judgment in judgments for ref in (judgment.subject, judgment.other)})
        with self.writer.begin() as connection:
            merges = read_merges(connection)
            members = sorted({member for key in keys for member in merges.group(key)})
            facts = MatchFacts(
                declarations=concept_declarations(connection, keys),
                definitions=read_concept_definitions(connection, keys),
                merges=merges,
                relations=concept_relations_naming(connection, members),
                rejected=person_rejected_relations(connection, members),
            )
            result = accept_matches(judgments, facts, producer, now)
            match result:
                case Accepted(claims=claims):
                    self.add(connection, claims=claims)
                case Refused():
                    pass
                case _:
                    assert_never(result)
        return result

    def hold(
        self,
        lease: LeaseId,
        parsed: Mapping[int, Finding],
        unparsed: tuple[str, ...],
        unparsable: int,
        now: AwareDatetime,
    ) -> FindingsHeld | SetHeld | Extracted | Reviewed | FindingsRefused | WrongTask | EndedLease:
        """
        Takes the findings that parse of a call that gave an argument that the tool does not take, with content. The
        argument costs no attempt and the lease stays as it is. Without a problem, the task stays open. A refused
        finding costs an attempt, as in each other submission. A judging task records nothing and stays open.
        `unparsed`: the problems of the findings that do not parse, `unparsable` of them.
        """
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match task_of_lease(tasks, lease):
                case ClaimedTask(kind=TaskKind.infer) as task:
                    return WrongTask(lease, task)
                case ClaimedTask() as task:
                    stored = self.store_findings(connection, task, parsed, now)
                    if unparsed or stored.checked.problems:
                        return self.settle_findings(connection, tasks, task, stored, unparsed, unparsable, now)
                    tasks.keep(task, stored.checked.claims)
                    return FindingsHeld(
                        task, len(stored.checked.claims), stored.held, (*stored.checked.notes, *stored.notes)
                    )
                case JudgingTask() as task:
                    return SetHeld(task)
                case EndedLease() as ended:
                    return ended
                case PendingTask() | DoneTask() | FailedTask() | SupersededTask() | None as other:
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)

    def hold_inferences(self, lease: LeaseId) -> SetHeld | WrongTask | EndedLease:
        """
        A call of an infer task that gave an argument that the tool does not take, with content. The findings of an
        infer task are one complete set, so the call records nothing, costs no attempt, and leaves the lease as it is.
        """
        with self.writer.begin() as connection:
            match task_of_lease(self.ledger.transaction(connection), lease):
                case ClaimedTask(kind=TaskKind.infer) as task:
                    return SetHeld(task)
                case EndedLease() as ended:
                    return ended
                case (
                    PendingTask()
                    | ClaimedTask()
                    | JudgingTask()
                    | DoneTask()
                    | FailedTask()
                    | SupersededTask()
                    | None as other
                ):
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)

    def refuse(
        self,
        lease: LeaseId,
        problems: tuple[str, ...],
        parsed: Mapping[int, Finding],
        unparsable: int,
        now: AwareDatetime,
        lines_without_concept: Sequence[int] = (),
    ) -> Extracted | Reviewed | FindingsRefused | Refusal | WrongTask | EndedLease:
        """
        Arguments that do not parse. Takes the findings that parse, and the line numbers of `lines_without_concept`
        that parse. Costs attempt.
        """
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match task_of_lease(tasks, lease):
                case ClaimedTask(kind=TaskKind.infer) as task:
                    return WrongTask(lease, task)
                case ClaimedTask() as task:
                    return self.take_findings(
                        connection, tasks, task, parsed, lines_without_concept, problems, unparsable, now
                    )
                case JudgingTask() as task:
                    return self.refusal(tasks, task, problems)
                case EndedLease() as ended:
                    return ended
                case PendingTask() | DoneTask() | FailedTask() | SupersededTask() | None as other:
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)

    def refusal(self, tasks: LedgerTransaction, task: ClaimedTask | JudgingTask, problems: tuple[str, ...]) -> Refusal:
        match tasks.refuse(task, problems):
            case ClaimedTask(attempts=attempts) | JudgingTask(attempts=attempts):
                return Refusal(problems=problems, attempts_left=self.settings.max_attempts - attempts)
            case FailedTask():
                self.ended = True
                return Refusal(problems=problems, attempts_left=0)
            case _ as unreachable:
                assert_never(unreachable)
