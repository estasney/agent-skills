"""
The imperative shell of one atlas directory. It reads sources, the index and the ledger, hands what it read to the
tested parts, and writes their results.

Each operation runs in one immediate transaction of the atlas database, which first syncs the index. So the
writers of one atlas run one after another, and each operation reads an index that holds every record. The caller
reads the clock once and passes the time in.
"""

import shutil
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import assert_never
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, ValidationError
from sqlalchemy import Connection

from agent_skills_mcp.atlas.base import ClaimId, ParsedSlug, WriterName, parse_writer_name
from agent_skills_mcp.atlas.catalog import Imported, RowsFile, parse_catalog
from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Reading, Rejected, Report, Script, Upheld
from agent_skills_mcp.atlas.db import AtlasDatabase
from agent_skills_mcp.atlas.declaration import ControlledStatement, accept_declarations
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.index import (
    Found,
    NamedDataset,
    State,
    Window,
    cited_by_unverified,
    claim_counts,
    claims_about,
    claims_citing,
    dataset_keys,
    declared_keys,
    describe_dataset,
    documents_below,
    held_claim_ids,
    latest_revision,
    processes_and_rules_declared_in,
    required_rules,
    things_named_in,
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
    Task,
    TaskKind,
)
from agent_skills_mcp.atlas.refs import CodebaseRef, DatasetRef, ProcessRef, SystemRef, key_of
from agent_skills_mcp.atlas.render import dataset_lines
from agent_skills_mcp.atlas.review import (
    Comparison,
    Judged,
    Judgment,
    RejectedJudgment,
    UpheldJudgment,
    accept_judgments,
    compare_extractions,
    record_verdicts,
)
from agent_skills_mcp.atlas.statements import RuleScope
from agent_skills_mcp.atlas.submission import (
    Accepted,
    Extraction,
    Finding,
    Grounding,
    Refused,
    SourceUnit,
    accept_extraction,
    dataset_flows,
    validation_problems,
)
from agent_skills_mcp.atlas.sync import sync_index
from agent_skills_mcp.atlas.units import document_revision, numbered_lines, split_into_units
from agent_skills_mcp.settings import AtlasSettings


@dataclass(frozen=True)
class CatalogImported:
    """
    `claims` counts only claims that the atlas did not hold, so a second import of the same file adds none. `gone`
    counts the definition files of an earlier import that this import no longer has.
    """

    claims: int
    definitions: int
    gone: int
    new_tasks: int


@dataclass(frozen=True)
class SourcesAdded:
    """`gone` counts the files that an earlier call found with one of the same patterns and that are no longer text."""

    files: int
    not_text: int
    gone: int
    new_tasks: int


@dataclass(frozen=True)
class DatasetsAdded:
    """`gone` counts the datasets that an earlier call rendered and that the atlas no longer declares."""

    datasets: int
    gone: int
    new_tasks: int


@dataclass(frozen=True)
class AtlasProgress:
    tasks: Progress
    claims: dict[State, int]


@dataclass(frozen=True)
class Assignment:
    """
    A claimed task and the declared things that its findings may mention: the keys of things other than datasets,
    then each dataset that the unit names, with its fields named there and the rules in force for it. `left_out`
    counts the keys that the bound on the list cut.
    """

    task: ClaimedTask
    declared: tuple[str, ...]
    datasets: tuple[NamedDataset, ...]
    left_out: int


@dataclass(frozen=True)
class WrongTask:
    """No task has the lease (`task` is None), or the task's stage does not take this submission."""

    lease: LeaseId
    task: Task | None


@dataclass(frozen=True)
class Refusal:
    """Nothing entered the atlas. With no attempt left, the task has failed."""

    problems: tuple[str, ...]
    attempts_left: int


@dataclass(frozen=True)
class Extracted:
    claims: int


@dataclass(frozen=True)
class Reviewed:
    """A non-empty `comparison.to_judge` means the task now waits for judgments."""

    comparison: Comparison


@dataclass(frozen=True)
class JudgmentsRecorded:
    verdicts: int


class RowSystem(BaseModel):
    """The member of a catalog row that names its system. The full parse of the row happens in the catalog import."""

    system: ParsedSlug


def system_of_rows(content: str) -> SystemRef | Refused:
    """The system that the first row names. The import refuses a later row that names another one."""
    for line, text in enumerate(numbered_lines(content), start=1):
        if not text.strip():
            continue
        try:
            row = RowSystem.model_validate_json(text)
        except ValidationError as error:
            return Refused(tuple(f"line {line}: {problem}" for problem in validation_problems(error)))
        return SystemRef(kind="system", system=row.system)
    return Refused(("the file holds no rows",))


def path_segment(name: str) -> str:
    """A name as one path segment: percent-encoded, and never `.`, `..` or a hidden file."""
    encoded = quote(name, safe=" ")
    return f"%2E{encoded[1:]}" if encoded.startswith(".") else encoded


def definitions_folder(system: SystemRef) -> str:
    return f"catalog/{system.system}/definitions"


def definition_document(system: SystemRef, subject: DatasetRef | ProcessRef) -> str:
    """The catalog names a routine inside its system, so the path of a definition leaves the home out."""
    names = "/".join(path_segment(name) for name in subject.path)
    return f"{definitions_folder(system)}/{subject.kind}/{names}.sql"


def text_of_file(path: Path) -> str | None:
    """None for a file that is not UTF-8 text."""
    data = path.read_bytes()
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def files_below(root: Path, pattern: str) -> list[Path]:
    """The files that match the pattern and that lie below the root, also after symbolic links are followed."""
    resolved_root = root.resolve()
    return sorted(
        path for path in root.glob(pattern) if path.is_file() and path.resolve().is_relative_to(resolved_root)
    )


def readings_to_write(
    current: Mapping[str, str], seen: Mapping[str, str], producer: Script, recorded: AwareDatetime
) -> list[Reading]:
    """
    `current` holds the revision of each document that a plan or an import finds now. `seen` holds the revision
    of the latest reading of each document that the plan or import covers. A document whose latest reading has
    its revision needs no new reading. A covered document that is not found now is gone: its reading has the
    revision of the empty text, so that every claim that cites it is stale.
    """
    gone = document_revision("")
    return [
        Reading(document=document, revision=revision, producer=producer, recorded=recorded)
        for document, revision in (
            *current.items(),
            *((document, gone) for document in seen if document not in current),
        )
        if seen.get(document) != revision
    ]


def gone_count(readings: Iterable[Reading]) -> int:
    gone = document_revision("")
    return sum(reading.revision == gone for reading in readings)


def window_of(unit: SourceUnit) -> Window:
    return Window(document=unit.document, revision=unit.revision, first_line=unit.first_line, last_line=unit.last_line)


def reviewed_by_model(found: Found) -> bool:
    """A script's claims are exact, so a verifier never judges them."""
    match found.claim.producer:
        case Script():
            return False
        case Agent() | Person():
            return True
        case _:
            assert_never(found.claim.producer)


def in_force(found: Found) -> bool:
    match found.state:
        case State.unverified | State.upheld | State.contested:
            return True
        case State.rejected | State.stale:
            return False
        case _:
            assert_never(found.state)


def grounding_of(index: Connection, findings: Sequence[Finding]) -> Grounding:
    """
    What the index holds that the findings must agree with: the declared things, the rules required on each
    dataset that the findings derive from, and the rule scopes in force on each dataset derived from it.
    """
    flows = dataset_flows(finding.statement for finding in findings)
    sources = {key_of(flow.source) for flow in flows}
    targets = {key_of(flow.target) for flow in flows}
    return Grounding(
        declared=declared_keys(index),
        required_rules={source: tuple(required_rules(index, source)) for source in sorted(sources)},
        held_scopes=tuple(
            found.claim.statement
            for target in sorted(targets)
            for found in claims_about(index, target)
            if in_force(found)
            and isinstance(found.claim.statement, RuleScope)
            and key_of(found.claim.statement.scope) == target
        ),
    )


def named_claims(judgments: Iterable[Judgment]) -> set[str]:
    """The ids of the claims that judgments judge or name as a replacement."""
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
    """
    An immediate transaction of the writer engine, in which the index already holds every complete line of the
    record files. A read runs in it too: a sync writes, and a read in the same transaction sees what it loaded.
    """
    with database.writer.begin() as connection:
        sync_index(connection, atlas_dir)
        yield connection


class AtlasService:
    """The build operations on one atlas directory, on the database of that directory."""

    def __init__(self, atlas_dir: Path, database: AtlasDatabase, settings: AtlasSettings) -> None:
        self.atlas_dir = atlas_dir
        self.database = database
        self.settings = settings
        self.files = AtlasFiles(atlas_dir)
        self.ledger = Ledger(lease=settings.lease, max_attempts=settings.max_attempts)

    def append_and_load(
        self,
        index: Connection,
        writer: WriterName,
        claims: Sequence[Claim] = (),
        verdicts: Sequence[Upheld | Rejected] = (),
        readings: Sequence[Reading] = (),
    ) -> None:
        """Appends the records to the writer's files and loads them into the index, inside the caller's transaction."""
        # The files are written before the task changes and before the commit. A crash in between leaves records
        # that the next sync loads, and a task that is as it was and is claimed again when its lease ends. A
        # commit first could leave a done task whose records were never written.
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
                    self.append_and_load(index, parse_writer_name(producer.name), claims=claims)
                case Refused():
                    pass
                case _:
                    assert_never(result)
        return result

    def import_catalog(self, content: str, now: AwareDatetime) -> CatalogImported | Refused:
        """
        `content` is a rows file, as the catalog module describes it. The atlas keeps a copy of it, the source
        text of each view and routine as a file, and an extract task for each unit of those files. The rows file
        and each definition file get a reading when their revision is new, and each definition file of an earlier
        import that this import lacks gets a reading of the empty text.
        """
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
            line_count = len(numbered_lines(content))
            held = {
                found.claim.id for found in claims_citing(index, Window(rows.document, rows.revision, 1, line_count))
            }
            new_claims = [claim for claim in imported.claims if claim.id not in held]
            rows_path = self.atlas_dir / rows.document
            rows_path.parent.mkdir(parents=True, exist_ok=True)
            rows_path.write_text(content, encoding="utf-8")
            folder = self.atlas_dir / definitions_folder(system)
            if folder.exists():
                shutil.rmtree(folder)
            current = {rows.document: rows.revision}
            planned: list[PlannedUnit] = []
            for definition in imported.definitions:
                document = definition_document(system, definition.subject)
                text = f"{definition.text}\n"
                path = self.atlas_dir / document
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                current[document] = document_revision(text)
                about = key_of(definition.subject)
                planned.extend(
                    PlannedUnit(unit, about) for unit in split_into_units(document, text, self.settings.unit_lines)
                )
            seen = {seen.document: seen.revision for seen in documents_below(index, definitions_folder(system))}
            rows_seen = latest_revision(index, rows.document)
            if rows_seen is not None:
                seen[rows.document] = rows_seen
            readings = readings_to_write(current, seen, script, now)
            self.append_and_load(
                index, parse_writer_name(f"catalog-{system.system}"), claims=new_claims, readings=readings
            )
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
        """
        The document name of a file is the key of its home, `/`, and its path below the root. A call covers the
        text files that its patterns find now and the documents that earlier calls on the home found with one of
        the same patterns. Each covered document gets a reading when its revision is new, and a covered document
        that is no longer a text file below the root gets a reading of the empty text.
        """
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
            current = {document: document_revision(text) for document, text in texts.items()}
            readings = readings_to_write(current, seen, script, now)
            self.append_and_load(index, parse_writer_name(script.name), readings=readings)
            new_tasks = tasks.plan_extracts(
                PlannedUnit(unit, home_key)
                for document, text in texts.items()
                for unit in split_into_units(document, text, self.settings.unit_lines)
            )
        return SourcesAdded(files=len(texts), not_text=len(not_text), gone=gone_count(readings), new_tasks=new_tasks)

    def add_datasets(self, system: SystemRef, now: AwareDatetime) -> DatasetsAdded | Refused:
        """
        One rendering of each dataset of the system, with the fields that the atlas knows from other sources. The
        document of a rendering is the dataset's key. Each rendering gets a reading when its revision is new, and
        the rendering of a dataset that the atlas no longer declares gets a reading of the empty text.
        """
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
            # A dataset key is `dataset:`, the system's name, `/` and the dataset's path.
            seen = {seen.document: seen.revision for seen in documents_below(index, f"dataset:{system.system}")}
            readings = readings_to_write(
                {key: document_revision(text) for key, text in texts.items()}, seen, script, now
            )
            self.append_and_load(index, parse_writer_name(script.name), readings=readings)
            new_tasks = tasks.plan_extracts(
                PlannedUnit(unit, key)
                for key, text in texts.items()
                for unit in split_into_units(key, text, self.settings.unit_lines)
            )
        return DatasetsAdded(datasets=len(texts), gone=gone_count(readings), new_tasks=new_tasks)

    def plan_reviews(self) -> ReviewsPlanned:
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            return tasks.plan_reviews(cited_by_unverified(index))

    def progress(self) -> AtlasProgress:
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            return AtlasProgress(tasks=tasks.progress(), claims=claim_counts(index))

    def claim_task(self, kind: TaskKind, worker: Agent, now: AwareDatetime) -> Assignment | None:
        """
        The declared things come in this order until the bound is reached: for a review, the processes and rules
        that claims of the unit declare; the things other than datasets and fields that the unit's text names;
        each dataset that the text names, with its fields; then the other systems, codebases and concepts.
        """
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            claimed = tasks.claim_next(kind, worker, now)
            if claimed is None:
                return None
            limit = self.settings.listed_keys
            match claimed.kind:
                case TaskKind.review:
                    in_unit = processes_and_rules_declared_in(index, window_of(claimed.unit))
                case TaskKind.extract:
                    in_unit = []
                case _:
                    assert_never(claimed.kind)
            first = in_unit[:limit]
            named = things_named_in(index, "\n".join(claimed.unit.lines), limit - len(first))
            listed = list(dict.fromkeys((*first, *named.things)))
            room = limit - len(first) - len(named.things) - sum(1 + len(dataset.fields) for dataset in named.datasets)
            general = [
                key
                for key in sorted(declared_keys(index))
                if key.startswith(("system:", "codebase:", "concept:")) and key not in listed
            ]
        return Assignment(
            task=claimed,
            declared=(*listed, *general[:room]),
            datasets=named.datasets,
            left_out=len(in_unit) - len(first) + named.left_out + len(general[room:]),
        )

    def submit_findings(
        self, lease: LeaseId, findings: Sequence[Finding], now: AwareDatetime
    ) -> Extracted | Reviewed | Refusal | WrongTask | EndedLease:
        """
        An extract task ends with the claims. A review task upholds the claims that the findings reproduce, adds
        the findings that state something new, and waits for judgments of the rest.
        """
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            match task_of_lease(tasks, lease):
                case ClaimedTask() as task:
                    pass
                case EndedLease() as ended:
                    return ended
                case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | None as other:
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
            writer = parse_writer_name(task.worker.name)
            match task.kind:
                case TaskKind.extract:
                    self.append_and_load(index, writer, claims=result.claims)
                    tasks.complete(task)
                    return Extracted(claims=len(result.claims))
                case TaskKind.review:
                    existing = [
                        found for found in claims_citing(index, window_of(task.unit)) if reviewed_by_model(found)
                    ]
                    comparison = compare_extractions(existing, result, task.worker, now)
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
                case PendingTask() | ClaimedTask() | DoneTask() | FailedTask() | None as other:
                    return WrongTask(lease, other)
                case _ as unreachable:
                    assert_never(unreachable)
            unit_claims: dict[ClaimId, Claim] = {
                found.claim.id: found.claim for found in claims_citing(index, window_of(task.unit))
            }
            missing = [claim_id for claim_id in task.to_judge if claim_id not in unit_claims]
            if missing:
                raise LookupError(f"task {task.id} lists claims that the index does not hold: {', '.join(missing)}")
            result = accept_judgments(
                judgments,
                [unit_claims[claim_id] for claim_id in task.to_judge],
                unit_claims.keys(),
                task.worker,
                now,
            )
            match result:
                case Refused(problems=problems):
                    return self.refusal(tasks, task, problems)
                case Judged(verdicts=verdicts):
                    self.append_and_load(index, parse_writer_name(task.worker.name), verdicts=verdicts)
                    tasks.complete(task)
                    return JudgmentsRecorded(verdicts=len(verdicts))
                case _:
                    assert_never(result)

    def record_verdicts(self, judgments: Sequence[Judgment], person: Person, now: AwareDatetime) -> Judged | Refused:
        """A person's decisions on any claims of the atlas, such as contested ones. No task is involved."""
        with synced_index(self.database, self.atlas_dir) as index:
            result = record_verdicts(judgments, held_claim_ids(index, named_claims(judgments)), person, now)
            match result:
                case Judged(verdicts=verdicts):
                    self.append_and_load(index, parse_writer_name(person.name), verdicts=verdicts)
                case Refused():
                    pass
                case _:
                    assert_never(result)
        return result

    def refuse(self, lease: LeaseId, problems: tuple[str, ...]) -> Refusal | WrongTask | EndedLease:
        """For a submission that did not parse, so no stage of the task could look at it. It still costs an attempt."""
        with synced_index(self.database, self.atlas_dir) as index:
            tasks = self.ledger.transaction(index)
            match task_of_lease(tasks, lease):
                case ClaimedTask() | JudgingTask() as task:
                    return self.refusal(tasks, task, problems)
                case EndedLease() as ended:
                    return ended
                case PendingTask() | DoneTask() | FailedTask() | None as other:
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
