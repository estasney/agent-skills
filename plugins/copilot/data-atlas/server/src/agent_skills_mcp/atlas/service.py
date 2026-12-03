"""
The imperative shell of one atlas directory. It reads sources, the index and the ledger, hands what it read to the
tested parts, and writes their results.

Each write to the record files happens inside one ledger transaction, together with the task change that goes with
it. So the writers of one atlas run one after another, and a write that fails leaves the task as it was. The caller
reads the clock once and passes the time in.
"""

import hashlib
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import assert_never
from urllib.parse import quote

from pydantic import AwareDatetime, BaseModel, ValidationError

from agent_skills_mcp.atlas.base import ClaimId, ParsedSlug, parse_writer_name
from agent_skills_mcp.atlas.catalog import Imported, RowsFile, parse_catalog
from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Reading, Report, Script
from agent_skills_mcp.atlas.declaration import ControlledStatement, accept_declarations
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.index import (
    Found,
    State,
    Window,
    cited_by_unverified,
    claim_counts,
    claims_citing,
    dataset_keys,
    declared_keys,
    describe_dataset,
)
from agent_skills_mcp.atlas.ledger import (
    ClaimedTask,
    DoneTask,
    FailedTask,
    JudgingTask,
    Ledger,
    LedgerTransaction,
    PendingTask,
    Progress,
    ReviewsPlanned,
    Task,
    TaskId,
    TaskKind,
)
from agent_skills_mcp.atlas.refs import CodebaseRef, DatasetRef, ProcessRef, SystemRef, key_of
from agent_skills_mcp.atlas.render import dataset_lines
from agent_skills_mcp.atlas.review import Comparison, Judged, Judgment, accept_judgments, compare_extractions
from agent_skills_mcp.atlas.submission import (
    Accepted,
    Extraction,
    Finding,
    Refused,
    SourceUnit,
    accept_extraction,
    validation_problems,
)
from agent_skills_mcp.atlas.sync import synced_index
from agent_skills_mcp.atlas.units import split_into_units
from agent_skills_mcp.settings import AtlasSettings


@dataclass(frozen=True)
class CatalogImported:
    """`claims` counts only claims that the atlas did not hold, so a second import of the same file adds none."""

    claims: int
    definitions: int
    new_tasks: int


@dataclass(frozen=True)
class SourcesAdded:
    files: int
    not_text: int
    new_tasks: int


@dataclass(frozen=True)
class DatasetsAdded:
    datasets: int
    new_tasks: int


@dataclass(frozen=True)
class AtlasProgress:
    tasks: Progress
    claims: dict[State, int]


@dataclass(frozen=True)
class Assignment:
    """A claimed task and the keys of the declared systems, codebases and concepts that a finding may mention."""

    task: ClaimedTask
    declared: tuple[str, ...]


@dataclass(frozen=True)
class WrongTask:
    """The task does not exist (`task` is None), or its stage does not take this submission."""

    task_id: TaskId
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
    for line, text in enumerate(content.splitlines(), start=1):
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


def definition_document(system: SystemRef, subject: DatasetRef | ProcessRef) -> str:
    """The catalog names a routine inside its system, so the path of a definition leaves the home out."""
    names = "/".join(path_segment(name) for name in subject.path)
    return f"catalog/{system.system}/definitions/{subject.kind}/{names}.sql"


def text_of_file(path: Path) -> str | None:
    """None for a file that is not UTF-8 text."""
    data = path.read_bytes()
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def files_below(root: Path, patterns: Sequence[str]) -> list[Path]:
    """The files that match a pattern and that lie below the root, also after symbolic links are followed."""
    resolved_root = root.resolve()
    found = {
        path
        for pattern in patterns
        for path in root.glob(pattern)
        if path.is_file() and path.resolve().is_relative_to(resolved_root)
    }
    return sorted(found)


def window_of(unit: SourceUnit) -> Window:
    return Window(document=unit.document, revision=unit.revision, first_line=unit.first_line, last_line=unit.last_line)


def reading_of(unit: SourceUnit, producer: Agent, recorded: AwareDatetime) -> Reading:
    return Reading(
        document=unit.document,
        revision=unit.revision,
        first_line=unit.first_line,
        last_line=unit.last_line,
        producer=producer,
        recorded=recorded,
    )


def reviewed_by_model(found: Found) -> bool:
    """A script's claims are exact, so a verifier never judges them."""
    match found.claim.producer:
        case Script():
            return False
        case Agent() | Person():
            return True
        case _:
            assert_never(found.claim.producer)


def task_or_none(tasks: LedgerTransaction, task_id: TaskId) -> Task | None:
    try:
        return tasks.task(task_id)
    except KeyError:
        return None


class AtlasService:
    """The build operations on one atlas directory."""

    def __init__(self, atlas_dir: Path, settings: AtlasSettings) -> None:
        self.atlas_dir = atlas_dir
        self.settings = settings
        self.files = AtlasFiles(atlas_dir)
        self.ledger = Ledger(atlas_dir, lease=settings.lease, max_attempts=settings.max_attempts)

    def declare(
        self, statements: Sequence[ControlledStatement], report: Report, producer: Agent, now: AwareDatetime
    ) -> Accepted | Refused:
        with self.ledger.transaction(), synced_index(self.atlas_dir) as index:
            result = accept_declarations(statements, report, declared_keys(index), producer, now)
            match result:
                case Accepted(claims=claims):
                    self.files.claims.append(parse_writer_name(producer.name), claims)
                case Refused():
                    pass
                case _:
                    assert_never(result)
        return result

    def import_catalog(self, content: str, now: AwareDatetime) -> CatalogImported | Refused:
        """
        `content` is a rows file, as the catalog module describes it. The atlas keeps a copy of it, the source
        text of each view and routine as a file, and an extract task for each unit of those files.
        """
        match system_of_rows(content):
            case Refused() as refused:
                return refused
            case SystemRef() as system:
                pass
            case _ as unreachable:
                assert_never(unreachable)
        rows = RowsFile(
            document=f"catalog/{system.system}/rows.jsonl",
            revision=hashlib.sha256(content.encode()).hexdigest()[:16],
            system=system,
        )
        script = Script(kind="script", name="catalog-import")
        line_count = len(content.splitlines())
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            match parse_catalog(content, rows, declared_keys(index), script, now):
                case Refused() as refused:
                    return refused
                case Imported() as imported:
                    pass
                case _ as unreachable:
                    assert_never(unreachable)
            held = {
                found.claim.id for found in claims_citing(index, Window(rows.document, rows.revision, 1, line_count))
            }
            new_claims = [claim for claim in imported.claims if claim.id not in held]
            rows_path = self.atlas_dir / rows.document
            rows_path.parent.mkdir(parents=True, exist_ok=True)
            rows_path.write_text(content, encoding="utf-8")
            if new_claims:
                writer = parse_writer_name(f"catalog-{system.system}")
                self.files.claims.append(writer, new_claims)
                self.files.readings.append(
                    writer,
                    [
                        Reading(
                            document=rows.document,
                            revision=rows.revision,
                            first_line=1,
                            last_line=line_count,
                            producer=script,
                            recorded=now,
                        )
                    ],
                )
            definitions = self.atlas_dir / "catalog" / system.system / "definitions"
            if definitions.exists():
                shutil.rmtree(definitions)
            units: list[SourceUnit] = []
            for definition in imported.definitions:
                document = definition_document(system, definition.subject)
                text = f"{definition.text}\n"
                path = self.atlas_dir / document
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                units.extend(split_into_units(document, text, self.settings.unit_lines))
            new_tasks = tasks.plan_extracts(units)
        return CatalogImported(claims=len(new_claims), definitions=len(imported.definitions), new_tasks=new_tasks)

    def add_sources(self, home: SystemRef | CodebaseRef, root: Path, patterns: Sequence[str]) -> SourcesAdded | Refused:
        """The document name of a file is the key of its home, `/`, and its path below the root."""
        if not root.is_dir():
            return Refused((f"{root} is not a directory",))
        home_key = key_of(home)
        texts: list[tuple[str, str]] = []
        not_text = 0
        for path in files_below(root, patterns):
            text = text_of_file(path)
            if text is None:
                not_text += 1
            else:
                texts.append((f"{home_key}/{path.relative_to(root).as_posix()}", text))
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            if home_key not in declared_keys(index):
                return Refused((f"{home_key} is not declared",))
            new_tasks = tasks.plan_extracts(
                unit for document, text in texts for unit in split_into_units(document, text, self.settings.unit_lines)
            )
        return SourcesAdded(files=len(texts), not_text=not_text, new_tasks=new_tasks)

    def add_datasets(self, system: SystemRef) -> DatasetsAdded | Refused:
        """One rendering of each dataset of the system, with the fields that the atlas knows from other sources."""
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            system_key = key_of(system)
            if system_key not in declared_keys(index):
                return Refused((f"{system_key} is not declared",))
            datasets = [describe_dataset(index, key) for key in dataset_keys(index, system_key)]
            new_tasks = tasks.plan_extracts(
                unit
                for dataset in datasets
                for unit in split_into_units(
                    dataset.key, "\n".join(dataset_lines(dataset)) + "\n", self.settings.unit_lines
                )
            )
        return DatasetsAdded(datasets=len(datasets), new_tasks=new_tasks)

    def plan_reviews(self) -> ReviewsPlanned:
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            return tasks.plan_reviews(cited_by_unverified(index))

    def progress(self) -> AtlasProgress:
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            return AtlasProgress(tasks=tasks.progress(), claims=claim_counts(index))

    def claim_task(self, kind: TaskKind, worker: Agent, now: AwareDatetime) -> Assignment | None:
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            claimed = tasks.claim_next(kind, worker, now)
            if claimed is None:
                return None
            declared = tuple(
                key for key in sorted(declared_keys(index)) if key.startswith(("system:", "codebase:", "concept:"))
            )
        return Assignment(task=claimed, declared=declared)

    def submit_findings(
        self, task_id: TaskId, findings: Sequence[Finding], now: AwareDatetime
    ) -> Extracted | Reviewed | Refusal | WrongTask:
        """
        An extract task ends with the claims and a reading. A review task upholds the claims that the findings
        reproduce, adds the findings that state something new, and waits for judgments of the rest.
        """
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            match task_or_none(tasks, task_id):
                case ClaimedTask() as task:
                    pass
                case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | None as other:
                    return WrongTask(task_id, other)
                case _ as unreachable:
                    assert_never(unreachable)
            result = accept_extraction(
                Extraction(findings=tuple(findings)), task.unit, declared_keys(index), task.worker, now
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
                    self.files.claims.append(writer, result.claims)
                    self.files.readings.append(writer, [reading_of(task.unit, task.worker, now)])
                    tasks.complete(task)
                    return Extracted(claims=len(result.claims))
                case TaskKind.review:
                    # No reading: the extraction of this revision wrote one. A later reading of an older revision
                    # would make the claims of a newer revision stale.
                    existing = [
                        found for found in claims_citing(index, window_of(task.unit)) if reviewed_by_model(found)
                    ]
                    comparison = compare_extractions(existing, result, task.worker, now)
                    self.files.claims.append(writer, comparison.new_claims)
                    self.files.verdicts.append(writer, comparison.upheld)
                    if comparison.to_judge:
                        tasks.start_judging(task, tuple(claim.id for claim in comparison.to_judge), now)
                    else:
                        tasks.complete(task)
                    return Reviewed(comparison)
                case _:
                    assert_never(task.kind)

    def submit_judgments(
        self, task_id: TaskId, judgments: Sequence[Judgment], now: AwareDatetime
    ) -> JudgmentsRecorded | Refusal | WrongTask:
        with self.ledger.transaction() as tasks, synced_index(self.atlas_dir) as index:
            match task_or_none(tasks, task_id):
                case JudgingTask() as task:
                    pass
                case PendingTask() | ClaimedTask() | DoneTask() | FailedTask() | None as other:
                    return WrongTask(task_id, other)
                case _ as unreachable:
                    assert_never(unreachable)
            unit_claims: dict[ClaimId, Claim] = {
                found.claim.id: found.claim for found in claims_citing(index, window_of(task.unit))
            }
            missing = [claim_id for claim_id in task.to_judge if claim_id not in unit_claims]
            if missing:
                raise LookupError(f"task {task_id} lists claims that the index does not hold: {', '.join(missing)}")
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
                    self.files.verdicts.append(parse_writer_name(task.worker.name), verdicts)
                    tasks.complete(task)
                    return JudgmentsRecorded(verdicts=len(verdicts))
                case _:
                    assert_never(result)

    def refuse(self, task_id: TaskId, problems: tuple[str, ...]) -> Refusal | WrongTask:
        """For a submission that did not parse, so no stage of the task could look at it. It still costs an attempt."""
        with self.ledger.transaction() as tasks:
            match task_or_none(tasks, task_id):
                case ClaimedTask() | JudgingTask() as task:
                    return self.refusal(tasks, task, problems)
                case PendingTask() | DoneTask() | FailedTask() | None as other:
                    return WrongTask(task_id, other)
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
