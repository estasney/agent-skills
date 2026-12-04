from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import assert_never

from pydantic import AwareDatetime
from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.boundary import Accepted, Refused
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
    Passage,
    Person,
    Reading,
    Rejected,
    Report,
    Script,
    State,
    Upheld,
    changed_documents,
    gone_count,
    holding_unit,
    reading_of,
)
from agent_skills_mcp.atlas.declaration import ControlledStatement, accept_declarations, declared_codebases
from agent_skills_mcp.atlas.index import (
    NamedDataset,
    about_of,
    add_documents,
    add_records,
    claim_counts,
    claims_about,
    claims_citing,
    claims_of_document,
    claims_with_ids,
    codebases_of_others,
    dataset_keys,
    declared_keys,
    describe_dataset,
    documents_below,
    held_claim_ids,
    kept_claims,
    latest_revision,
    processes_and_rules_declared_by,
    required_rules,
    rules_in_scope,
    things_named_in,
    unverified_by_models,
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
    TaskKind,
    Unplanned,
)
from agent_skills_mcp.atlas.plan import Batch, plan_problems
from agent_skills_mcp.atlas.refs import CodebaseRef, SystemRef, key_of
from agent_skills_mcp.atlas.render import dataset_lines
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
from agent_skills_mcp.atlas.search import Stamp, read_database_stamp
from agent_skills_mcp.atlas.statements import RuleScope
from agent_skills_mcp.atlas.submission import (
    Finding,
    Grounding,
    RuleExpression,
    accept_extraction,
    dataset_flows,
    rule_comparison_datasets,
)
from agent_skills_mcp.atlas.units import DocumentText, Reader, SourceUnit, Window, document_revision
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
    gone: int


@dataclass(frozen=True)
class DatasetsAdded:
    """Dataset add counts."""

    datasets: int
    gone: int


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


@dataclass(frozen=True)
class Extracted:
    """`dropped`: refused findings left out when the attempts ran out."""

    claims: int
    dropped: int = 0


@dataclass(frozen=True)
class Reviewed:
    """Non-empty `comparison.to_judge`: waiting for judgments."""

    comparison: Comparison
    dropped: int = 0


@dataclass(frozen=True)
class JudgmentsRecorded:
    verdicts: int


def text_of_file(path: Path) -> str | None:
    """None if not UTF-8."""
    data = path.read_bytes()
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def files_below(root: Path, pattern: str) -> list[Path]:
    """Follows symlinks."""
    resolved_root = root.resolve()
    return sorted(
        path for path in root.glob(pattern) if path.is_file() and path.resolve().is_relative_to(resolved_root)
    )


def readings_of(
    connection: Connection, changed: Mapping[str, str], producer: Script, recorded: AwareDatetime
) -> list[Reading]:
    """Readings of changed documents."""
    return [
        reading_of(document, text, claims_of_document(connection, document), producer, recorded)
        for document, text in changed.items()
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


def grounding_of(connection: Connection, findings: Sequence[Finding]) -> Grounding:
    """Index facts findings must match."""
    flows = dataset_flows(finding.statement for finding in findings)
    sources = {key_of(flow.source) for flow in flows}
    targets = {key_of(flow.target) for flow in flows}
    declared = declared_keys(connection)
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
    )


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


def task_of_lease(tasks: LedgerTransaction, lease: LeaseId) -> Task | EndedLease | None:
    try:
        return tasks.task_of_lease(lease)
    except KeyError:
        return None


class AtlasService:
    """Build operations of one project."""

    def __init__(self, writer: Engine, settings: AtlasSettings, project: str) -> None:
        self.writer = writer
        self.settings = settings
        self.project = project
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
    ) -> None:
        """Keep stamp and touched keys for the search index."""
        if self.before is None:
            self.before = read_database_stamp(connection)
        self.touched |= add_records(connection, self.project, claims, verdicts, readings)

    def read_documents(
        self,
        connection: Connection,
        tasks: LedgerTransaction,
        current: Sequence[DocumentText],
        seen: Mapping[str, str],
        producer: Script,
        now: AwareDatetime,
    ) -> list[Reading]:
        """Store texts, read changed documents, supersede their old tasks."""
        texts = {source.document: source.text for source in current}
        changed = changed_documents(texts, seen)
        gone = [
            DocumentText(document, text, about_of(connection, document, seen[document]))
            for document, text in changed.items()
            if document not in texts
        ]
        add_documents(connection, [*current, *gone])
        readings = readings_of(connection, changed, producer, now)
        for reading in readings:
            self.ended |= tasks.supersede(reading.document, reading.revision) > 0
        self.add(connection, readings=readings)
        return readings

    def declare(
        self, statements: Sequence[ControlledStatement], report: Report, producer: Agent, now: AwareDatetime
    ) -> Accepted | Refused:
        with self.writer.begin() as connection:
            taken = codebases_of_others(connection, self.project)
            claimed = [key for key in declared_codebases(statements) if key in taken]
            if claimed:
                return Refused(tuple(f"{key} belongs to another project" for key in claimed))
            result = accept_declarations(statements, report, declared_keys(connection), producer, now)
            match result:
                case Accepted(claims=claims):
                    self.add(connection, claims=claims)
                case Refused():
                    pass
                case _:
                    assert_never(result)
        return result

    def import_catalog(self, content: str, now: AwareDatetime) -> CatalogImported | Refused:
        """Import catalog rows."""
        match system_of_rows(content):
            case Refused() as refused:
                return refused
            case SystemRef() as system:
                pass
            case _ as unreachable:
                assert_never(unreachable)
        rows = RowsFile(
            document=f"catalog/{system.system}/rows.jsonl", revision=document_revision(content), system=system
        )
        script = Script(kind="script", name="catalog-import")
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match parse_catalog(content, rows, declared_keys(connection), script, now):
                case Refused() as refused:
                    return refused
                case Imported() as imported:
                    pass
                case _ as unreachable:
                    assert_never(unreachable)
            current = [
                DocumentText(rows.document, content, key_of(system), Reader.script),
                *(
                    DocumentText(
                        definition_document(system, definition.subject),
                        f"{definition.text}\n",
                        key_of(definition.subject),
                    )
                    for definition in imported.definitions
                ),
            ]
            seen = {seen.document: seen.revision for seen in documents_below(connection, definitions_folder(system))}
            rows_seen = latest_revision(connection, rows.document)
            if rows_seen is not None:
                seen[rows.document] = rows_seen
            readings = self.read_documents(connection, tasks, current, seen, script, now)
            # After the readings, so kept rows hold their statement.
            new_claims = not_held(imported.claims, claims_of_document(connection, rows.document), content)
            self.add(connection, claims=new_claims)
        return CatalogImported(claims=len(new_claims), definitions=len(imported.definitions), gone=gone_count(readings))

    def add_sources(
        self, home: SystemRef | CodebaseRef, root: Path, patterns: Sequence[str], now: AwareDatetime
    ) -> SourcesAdded | Refused:
        """Read files matching patterns."""
        if not root.is_dir():
            return Refused((f"{root} is not a directory",))
        home_key = key_of(home)
        texts: dict[str, str] = {}
        found: dict[str, list[str]] = {}
        not_text: set[Path] = set()
        for pattern in patterns:
            found[pattern] = []
            for path in files_below(root, pattern):
                document = f"{home_key}/{path.relative_to(root).as_posix()}"
                text = text_of_file(path)
                if text is None:
                    not_text.add(path)
                else:
                    texts[document] = text
                    found[pattern].append(document)
        script = Script(kind="script", name="add-sources")
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            if home_key not in declared_keys(connection):
                return Refused((f"{home_key} is not declared",))
            if home_key in codebases_of_others(connection, self.project):
                return Refused((f"{home_key} belongs to another project",))
            covered = tasks.earlier_matches(home_key, found) | texts.keys()
            seen = {
                seen.document: seen.revision
                for seen in documents_below(connection, home_key)
                if seen.document in covered
            }
            current = [DocumentText(document, text, home_key) for document, text in texts.items()]
            readings = self.read_documents(connection, tasks, current, seen, script, now)
        return SourcesAdded(files=len(texts), not_text=len(not_text), gone=gone_count(readings))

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
            seen = {seen.document: seen.revision for seen in documents_below(connection, f"dataset:{system.system}")}
            current = [DocumentText(key, text, key) for key, text in texts.items()]
            readings = self.read_documents(connection, tasks, current, seen, script, now)
        return DatasetsAdded(datasets=len(texts), gone=gone_count(readings))

    def unplanned(self) -> list[Unplanned]:
        with self.writer.begin() as connection:
            return self.ledger.transaction(connection).unplanned()

    def plan(self, batches: Sequence[Batch]) -> Planned | Refused:
        """Extract tasks for the planner's batches."""
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            unplanned = {found.document: found for found in tasks.unplanned()}
            problems = plan_problems(batches, unplanned, tasks.open_batches())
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
                    case Report():
                        raise ValueError(f"{claim.id} has a report, but only passage claims are reviewed")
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

    def build_running(self) -> bool:
        """A task is open."""
        with self.writer.begin() as connection:
            return self.ledger.transaction(connection).has_open_tasks()

    def progress(self) -> AtlasProgress:
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            return AtlasProgress(tasks=tasks.progress(), claims=claim_counts(connection))

    def claim_task(self, kind: TaskKind, batch: str, worker: Agent, now: AwareDatetime) -> Assignment | None:
        """Claim the batch's next task with its known things."""
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            claimed = tasks.claim_next(kind, batch, worker, now)
            if claimed is None:
                return None
            limit = self.settings.listed_keys
            match claimed.kind:
                case TaskKind.review:
                    in_unit = processes_and_rules_declared_by(
                        connection, [found.claim.id for found in claims_of_unit(connection, tasks, claimed.unit)]
                    )
                case TaskKind.extract:
                    in_unit = []
                case _:
                    assert_never(claimed.kind)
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
        return Assignment(
            task=claimed,
            declared=(*listed, *general[:room]),
            datasets=datasets,
            left_out=len(in_unit) - len(first) + named.left_out + len(general[room:]),
        )

    def submit_findings(
        self, lease: LeaseId, findings: Sequence[Finding], now: AwareDatetime
    ) -> Extracted | Reviewed | FindingsRefused | WrongTask | EndedLease:
        """Extract ends. Review compares."""
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match task_of_lease(tasks, lease):
                case ClaimedTask() as task:
                    return self.take_findings(connection, tasks, task, dict(enumerate(findings)), (), 0, now)
                case EndedLease() as ended:
                    return ended
                case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | SupersededTask() | None as other:
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)

    def take_findings(
        self,
        connection: Connection,
        tasks: LedgerTransaction,
        task: ClaimedTask,
        findings: Mapping[int, Finding],
        unparsed: tuple[str, ...],
        unparsable: int,
        now: AwareDatetime,
    ) -> Extracted | Reviewed | FindingsRefused:
        """Keep good findings. A refusal costs an attempt."""
        checked = accept_extraction(
            findings, task.unit, grounding_of(connection, list(findings.values())), task.worker, now
        )
        problems = (*unparsed, *checked.problems)
        match task.kind:
            case TaskKind.extract:
                new_claims = not_held(
                    checked.claims, claims_of_document(connection, task.unit.document), task.unit.text
                )
                self.add(connection, claims=new_claims)
            case TaskKind.review:
                new_claims = ()
            case _:
                assert_never(task.kind)
        accepted = (*task.accepted, *checked.claims)
        if problems and (task.attempts + 1 < self.settings.max_attempts or not accepted):
            match tasks.refuse(task, problems, checked.claims):
                case ClaimedTask(attempts=attempts):
                    left = self.settings.max_attempts - attempts
                case FailedTask():
                    left = 0
                    self.ended = True
                case JudgingTask() as other:
                    raise ValueError(f"task {other.id} was refused findings but reads as judging")
                case _ as unreachable:
                    assert_never(unreachable)
            return FindingsRefused(accepted=len(checked.claims), problems=problems, attempts_left=left)
        dropped = len(checked.refused) + unparsable if problems else 0
        dropped_lines = (f"{dropped} findings were dropped when the attempts ran out", *problems) if problems else ()
        match task.kind:
            case TaskKind.extract:
                tasks.complete(task, dropped_lines)
                self.ended = True
                return Extracted(claims=len(new_claims), dropped=dropped)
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
                if comparison.to_judge:
                    tasks.start_judging(task, tuple(claim.id for claim in comparison.to_judge), now, dropped_lines)
                else:
                    tasks.complete(task, dropped_lines)
                    self.ended = True
                return Reviewed(comparison, dropped=dropped)
            case _:
                assert_never(task.kind)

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

    def refuse(
        self,
        lease: LeaseId,
        problems: tuple[str, ...],
        parsed: Mapping[int, Finding],
        unparsable: int,
        now: AwareDatetime,
    ) -> Extracted | Reviewed | FindingsRefused | Refusal | WrongTask | EndedLease:
        """Arguments that do not parse. Takes the findings that parse. Costs attempt."""
        with self.writer.begin() as connection:
            tasks = self.ledger.transaction(connection)
            match task_of_lease(tasks, lease):
                case ClaimedTask() as task:
                    return self.take_findings(connection, tasks, task, parsed, problems, unparsable, now)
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
