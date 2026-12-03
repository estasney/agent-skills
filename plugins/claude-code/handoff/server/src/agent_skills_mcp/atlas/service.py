"""Imperative shell of one atlas directory. One immediate transaction per operation, after a sync."""

import shutil
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import assert_never

from pydantic import AwareDatetime
from sqlalchemy import Connection

from agent_skills_mcp.atlas.base import WriterName, parse_bare_name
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
from agent_skills_mcp.atlas.db import AtlasDatabase
from agent_skills_mcp.atlas.declaration import ControlledStatement, accept_declarations
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.index import (
    NamedDataset,
    claim_counts,
    claims_about,
    claims_citing,
    claims_of_document,
    claims_with_ids,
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
)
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
from agent_skills_mcp.atlas.statements import RuleScope
from agent_skills_mcp.atlas.submission import (
    Extraction,
    Finding,
    Grounding,
    RuleExpression,
    accept_extraction,
    boundary_problems,
    dataset_flows,
    rule_comparison_datasets,
)
from agent_skills_mcp.atlas.sync import sync_index
from agent_skills_mcp.atlas.units import SourceUnit, Window, document_revision, split_into_units
from agent_skills_mcp.settings import AtlasSettings


@dataclass(frozen=True)
class CatalogImported:
    """`claims` counts new claims. `gone` counts definition files no longer present."""

    claims: int
    definitions: int
    gone: int
    new_tasks: int


@dataclass(frozen=True)
class SourcesAdded:
    """`gone` counts earlier matches that are no longer text."""

    files: int
    not_text: int
    gone: int
    new_tasks: int


@dataclass(frozen=True)
class DatasetsAdded:
    """`gone` counts earlier renderings no longer declared."""

    datasets: int
    gone: int
    new_tasks: int


@dataclass(frozen=True)
class AtlasProgress:
    tasks: Progress
    claims: dict[State, int]


@dataclass(frozen=True)
class Assignment:
    """A claimed task and the declared things its findings may mention. `left_out` counts keys cut by the bound."""

    task: ClaimedTask
    declared: tuple[str, ...]
    datasets: tuple[NamedDataset, ...]
    left_out: int


@dataclass(frozen=True)
class WrongTask:
    """No task has the lease, or its stage refuses this submission."""

    lease: LeaseId
    task: Task | None


@dataclass(frozen=True)
class Refusal:
    """Nothing entered the atlas. With no attempt left, the task failed."""

    problems: tuple[str, ...]
    attempts_left: int


@dataclass(frozen=True)
class Extracted:
    claims: int


@dataclass(frozen=True)
class Reviewed:
    """Non-empty `comparison.to_judge`: waiting for judgments."""

    comparison: Comparison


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
    """Files matching the pattern below the root, links followed."""
    resolved_root = root.resolve()
    return sorted(
        path for path in root.glob(pattern) if path.is_file() and path.resolve().is_relative_to(resolved_root)
    )


def readings_of(
    index: Connection, changed: Mapping[str, str], producer: Script, recorded: AwareDatetime
) -> list[Reading]:
    """One reading per changed document, with its held claims."""
    return [
        reading_of(document, text, claims_of_document(index, document), producer, recorded)
        for document, text in changed.items()
    ]


def readings_with_tasks(
    index: Connection, tasks: LedgerTransaction, changed: Mapping[str, str], producer: Script, recorded: AwareDatetime
) -> list[Reading]:
    """`readings_of`, and supersede tasks of other revisions."""
    readings = readings_of(index, changed, producer, recorded)
    for reading in readings:
        tasks.supersede(reading.document, reading.revision)
    return readings


def claims_of_unit(index: Connection, tasks: LedgerTransaction, unit: SourceUnit) -> list[Found]:
    """Claims citing the unit, plus kept claims that belong to it."""
    kept = kept_claims(index, unit.document)
    kept_ids = {found.claim.id for found in kept}
    cited = [found for found in claims_citing(index, unit.window) if found.claim.id not in kept_ids]
    latest = latest_revision(index, unit.document)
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


def grounding_of(index: Connection, findings: Sequence[Finding]) -> Grounding:
    """Index facts the findings must agree with: declared things and the rules that apply to the datasets involved."""
    flows = dataset_flows(finding.statement for finding in findings)
    sources = {key_of(flow.source) for flow in flows}
    targets = {key_of(flow.target) for flow in flows}
    declared = declared_keys(index)
    return Grounding(
        declared=declared,
        required_rules={source: tuple(required_rules(index, source)) for source in sorted(sources)},
        rules_in_scope={
            dataset: tuple(
                RuleExpression(rule=rule.rule, expression=rule.expression) for rule in rules_in_scope(index, dataset)
            )
            for dataset in rule_comparison_datasets(findings, declared)
        },
        held_scopes=tuple(
            found.claim.statement
            for target in sorted(targets)
            for found in claims_about(index, target)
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


@contextmanager
def synced_index(database: AtlasDatabase, atlas_dir: Path) -> Generator[Connection]:
    """Immediate writer transaction over a synced index."""
    with database.writer.begin() as connection:
        sync_index(connection, atlas_dir)
        yield connection


class AtlasService:
    """Build operations on one atlas directory."""

    def __init__(self, atlas_dir: Path, database: AtlasDatabase, settings: AtlasSettings) -> None:
        self.atlas_dir = atlas_dir
        self.database = database
        self.settings = settings
        self.files = AtlasFiles(atlas_dir)
        self.ledger = Ledger(settings)

    def append_and_load(
        self,
        index: Connection,
        writer: WriterName,
        claims: Sequence[Claim] = (),
        verdicts: Sequence[Upheld | Rejected] = (),
        readings: Sequence[Reading] = (),
    ) -> None:
        """Append records and load them, in the caller's transaction."""
        # Write files before the task change and commit. A crash leaves records for the next sync and a reclaimable
        # task.
        if claims:
            self.files.claims.append(writer, claims)
        if verdicts:
            self.files.verdicts.append(writer, verdicts)
        if readings:
            self.files.readings.append(writer, readings)
        sync_index(index, self.atlas_dir)

    def declare(
        self, statements: Sequence[ControlledStatement], report: Report, producer: Agent, now: AwareDatetime
    ) -> Accepted | Refused:
        with synced_index(self.database, self.atlas_dir) as index:
            result = accept_declarations(statements, report, declared_keys(index), producer, now)
            match result:
                case Accepted(claims=claims):
                    self.append_and_load(index, WriterName(parse_bare_name(producer.name)), claims=claims)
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
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            match parse_catalog(content, rows, declared_keys(index), script, now):
                case Refused() as refused:
                    return refused
                case Imported() as imported:
                    pass
                case _ as unreachable:
                    assert_never(unreachable)
            rows_path = self.atlas_dir / rows.document
            rows_path.parent.mkdir(parents=True, exist_ok=True)
            rows_path.write_text(content, encoding="utf-8")
            folder = self.atlas_dir / definitions_folder(system)
            if folder.exists():
                shutil.rmtree(folder)
            current = {rows.document: content}
            planned: list[PlannedUnit] = []
            for definition in imported.definitions:
                document = definition_document(system, definition.subject)
                text = f"{definition.text}\n"
                path = self.atlas_dir / document
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                current[document] = text
                about = key_of(definition.subject)
                planned.extend(
                    PlannedUnit(unit, about) for unit in split_into_units(document, text, self.settings.unit_lines)
                )
            seen = {seen.document: seen.revision for seen in documents_below(index, definitions_folder(system))}
            rows_seen = latest_revision(index, rows.document)
            if rows_seen is not None:
                seen[rows.document] = rows_seen
            readings = readings_with_tasks(index, tasks, changed_documents(current, seen), script, now)
            writer = WriterName(parse_bare_name(f"catalog-{system.system}"))
            self.append_and_load(index, writer, readings=readings)
            # After the readings, so kept rows hold their statement.
            new_claims = not_held(imported.claims, claims_of_document(index, rows.document), content)
            self.append_and_load(index, writer, claims=new_claims)
            new_tasks = tasks.plan_extracts(planned)
        return CatalogImported(
            claims=len(new_claims),
            definitions=len(imported.definitions),
            gone=gone_count(readings),
            new_tasks=new_tasks,
        )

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
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            if home_key not in declared_keys(index):
                return Refused((f"{home_key} is not declared",))
            covered = tasks.earlier_matches(home_key, found) | texts.keys()
            seen = {
                seen.document: seen.revision for seen in documents_below(index, home_key) if seen.document in covered
            }
            readings = readings_with_tasks(index, tasks, changed_documents(texts, seen), script, now)
            self.append_and_load(index, WriterName(parse_bare_name(script.name)), readings=readings)
            new_tasks = tasks.plan_extracts(
                PlannedUnit(unit, home_key)
                for document, text in texts.items()
                for unit in split_into_units(document, text, self.settings.unit_lines)
            )
        return SourcesAdded(files=len(texts), not_text=len(not_text), gone=gone_count(readings), new_tasks=new_tasks)

    def add_datasets(self, system: SystemRef, now: AwareDatetime) -> DatasetsAdded | Refused:
        """Render each dataset of the system. A dataset no longer declared gets an empty reading."""
        script = Script(kind="script", name="add-datasets")
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            system_key = key_of(system)
            if system_key not in declared_keys(index):
                return Refused((f"{system_key} is not declared",))
            texts = {
                key: "\n".join(dataset_lines(describe_dataset(index, key))) + "\n"
                for key in dataset_keys(index, system_key)
            }
            seen = {seen.document: seen.revision for seen in documents_below(index, f"dataset:{system.system}")}
            readings = readings_with_tasks(index, tasks, changed_documents(texts, seen), script, now)
            self.append_and_load(index, WriterName(parse_bare_name(script.name)), readings=readings)
            new_tasks = tasks.plan_extracts(
                PlannedUnit(unit, key)
                for key, text in texts.items()
                for unit in split_into_units(key, text, self.settings.unit_lines)
            )
        return DatasetsAdded(datasets=len(texts), gone=gone_count(readings), new_tasks=new_tasks)

    def plan_reviews(self) -> ReviewsPlanned:
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            read: dict[str, str | None] = {}
            latest_units: dict[str, tuple[SourceUnit, ...]] = {}
            windows: list[Window] = []
            unplaced = 0
            for claim in unverified_by_models(index):
                match claim.evidence:
                    case Passage() as passage:
                        pass
                    case Report():
                        raise ValueError(f"{claim.id} has a report, but only passage claims are reviewed")
                    case _:
                        assert_never(claim.evidence)
                if passage.document not in read:
                    read[passage.document] = latest_revision(index, passage.document)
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

    def progress(self) -> AtlasProgress:
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            return AtlasProgress(tasks=tasks.progress(), claims=claim_counts(index))

    def claim_task(self, kind: TaskKind, worker: Agent, now: AwareDatetime) -> Assignment | None:
        """
        Listing order until the bound: review declarations, named non-datasets, named datasets with fields, other homes,
        then concepts for a rendering.
        """
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            claimed = tasks.claim_next(kind, worker, now)
            if claimed is None:
                return None
            limit = self.settings.listed_keys
            match claimed.kind:
                case TaskKind.review:
                    in_unit = processes_and_rules_declared_by(
                        index, [found.claim.id for found in claims_of_unit(index, tasks, claimed.unit)]
                    )
                case TaskKind.extract:
                    in_unit = []
                case _:
                    assert_never(claimed.kind)
            first = in_unit[:limit]
            named = things_named_in(index, claimed.unit.text, limit - len(first))
            # A rendering already shows its own fields and rules.
            rendering = claimed.unit.document == claimed.about
            datasets = tuple(dataset for dataset in named.datasets if not rendering or dataset.key != claimed.about)
            listed = list(dict.fromkeys((*first, *named.things)))
            room = limit - len(first) - len(named.things) - sum(1 + len(dataset.fields) for dataset in datasets)
            # A rendering lists every concept.
            kinds = ("system:", "codebase:", "concept:") if rendering else ("system:", "codebase:")
            general = [key for key in sorted(declared_keys(index)) if key.startswith(kinds) and key not in listed]
        return Assignment(
            task=claimed,
            declared=(*listed, *general[:room]),
            datasets=datasets,
            left_out=len(in_unit) - len(first) + named.left_out + len(general[room:]),
        )

    def submit_findings(
        self, lease: LeaseId, findings: Sequence[Finding], now: AwareDatetime
    ) -> Extracted | Reviewed | Refusal | WrongTask | EndedLease:
        """Extract: end with the claims. Review: uphold reproduced, add new, wait for judgments on the rest."""
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            match task_of_lease(tasks, lease):
                case ClaimedTask() as task:
                    pass
                case EndedLease() as ended:
                    return ended
                case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | SupersededTask() | None as other:
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)
            result = accept_extraction(
                Extraction(findings=tuple(findings)), task.unit, grounding_of(index, findings), task.worker, now
            )
            match result:
                case Refused(problems=problems):
                    return self.refusal(tasks, task, problems)
                case Accepted():
                    pass
                case _:
                    assert_never(result)
            writer = WriterName(parse_bare_name(task.worker.name))
            match task.kind:
                case TaskKind.extract:
                    new_claims = not_held(result.claims, claims_of_document(index, task.unit.document), task.unit.text)
                    self.append_and_load(index, writer, claims=new_claims)
                    tasks.complete(task)
                    return Extracted(claims=len(new_claims))
                case TaskKind.review:
                    comparison = compare_extractions(
                        [found for found in claims_of_unit(index, tasks, task.unit) if reviewed_by_model(found)],
                        claims_of_document(index, task.unit.document),
                        task.unit.text,
                        result,
                        task.worker,
                        now,
                    )
                    self.append_and_load(index, writer, claims=comparison.new_claims, verdicts=comparison.upheld)
                    if comparison.to_judge:
                        tasks.start_judging(task, tuple(claim.id for claim in comparison.to_judge), now)
                    else:
                        tasks.complete(task)
                    return Reviewed(comparison)
                case _:
                    assert_never(task.kind)

    def submit_judgments(
        self, lease: LeaseId, judgments: Sequence[Judgment], now: AwareDatetime
    ) -> JudgmentsRecorded | Refusal | WrongTask | EndedLease:
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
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
            listed = claims_with_ids(index, task.to_judge)
            missing = [claim_id for claim_id in task.to_judge if claim_id not in listed]
            if missing:
                raise LookupError(f"task {task.id} lists claims that the index does not hold: {', '.join(missing)}")
            result = accept_judgments(
                judgments,
                [listed[claim_id].claim for claim_id in task.to_judge],
                {found.claim.id for found in claims_of_unit(index, tasks, task.unit)} | listed.keys(),
                task.worker,
                now,
            )
            match result:
                case Refused(problems=problems):
                    return self.refusal(tasks, task, problems)
                case Judged(verdicts=verdicts):
                    self.append_and_load(index, WriterName(parse_bare_name(task.worker.name)), verdicts=verdicts)
                    tasks.complete(task)
                    return JudgmentsRecorded(verdicts=len(verdicts))
                case _:
                    assert_never(result)

    def record_verdicts(self, judgments: Sequence[Judgment], person: Person, now: AwareDatetime) -> Judged | Refused:
        """A person's verdicts. No task."""
        with synced_index(self.database, self.atlas_dir) as index:
            result = record_verdicts(judgments, held_claim_ids(index, named_claims(judgments)), person, now)
            match result:
                case Judged(verdicts=verdicts):
                    self.append_and_load(index, WriterName(parse_bare_name(person.name)), verdicts=verdicts)
                case Refused():
                    pass
                case _:
                    assert_never(result)
        return result

    def refuse(
        self, lease: LeaseId, problems: tuple[str, ...], parsed: Mapping[int, Finding]
    ) -> Refusal | WrongTask | EndedLease:
        """A partly parsed submission. Costs an attempt."""
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            match task_of_lease(tasks, lease):
                case ClaimedTask() as task:
                    grounding = grounding_of(index, list(parsed.values()))
                    return self.refusal(tasks, task, (*problems, *boundary_problems(parsed, task.unit, grounding)))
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
                return Refusal(problems=problems, attempts_left=0)
            case _ as unreachable:
                assert_never(unreachable)
