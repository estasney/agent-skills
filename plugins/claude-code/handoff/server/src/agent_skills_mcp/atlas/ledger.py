from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import NewType, Protocol, assert_never

from pydantic import BaseModel, ConfigDict, JsonValue
from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    Update,
    and_,
    case,
    delete,
    false,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import Insert, insert
from sqlalchemy.orm import InstrumentedAttribute, aliased
from sqlalchemy.sql import Subquery

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import ClaimId, ParsedClaimId
from agent_skills_mcp.atlas.claims import Agent, Claim, UnrecognizedFinding, accepted_claim
from agent_skills_mcp.atlas.units import Reader, SourceUnit, Window, names_identifier, numbered_lines
from agent_skills_mcp.settings import AtlasSettings

TaskId = NewType("TaskId", int)
LeaseId = NewType("LeaseId", int)
"""One worker's hold on a task. A later claim ends it."""

type TaskSelect = Select[
    int,
    str,
    str,
    str,
    int,
    int,
    str,
    str,
    str,
    int | None,
    str | None,
    str | None,
    int | None,
    int,
    int,
    list[str] | None,
    list[str] | None,
    list[dict[str, object]] | None,
]
"""The columns of `TaskRow`, in its order."""

type Task = PendingTask | ClaimedTask | JudgingTask | DoneTask | FailedTask | SupersededTask


class TaskKind(StrEnum):
    """
    extract: an agent states what a unit of source shows. review: another agent checks those claims. infer: an
    agent states what the claims about a rendered dataset show, each statement resting on claims in force.
    """

    extract = "extract"
    review = "review"
    infer = "infer"


class TaskState(StrEnum):
    pending = "pending"
    claimed = "claimed"
    judging = "judging"
    done = "done"
    failed = "failed"
    superseded = "superseded"


@dataclass(frozen=True)
class PendingTask:
    id: TaskId
    kind: TaskKind
    unit: SourceUnit


@dataclass(frozen=True)
class ClaimedTask:
    """Held under a lease."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit
    about: str
    lease: LeaseId
    worker: Agent
    leased: datetime
    attempts: int
    accepted: tuple[Claim | UnrecognizedFinding, ...]
    """Claims of findings accepted under earlier refusals."""


@dataclass(frozen=True)
class JudgingTask:
    """A review task waiting for judgments."""

    id: TaskId
    unit: SourceUnit
    lease: LeaseId
    worker: Agent
    leased: datetime
    attempts: int
    to_judge: tuple[ClaimId, ...]


@dataclass(frozen=True)
class DoneTask:
    id: TaskId
    kind: TaskKind
    unit: SourceUnit


@dataclass(frozen=True)
class FailedTask:
    """Out of attempts. `retryable`: another agent can take it once more."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit
    problems: tuple[str, ...]
    retryable: bool


@dataclass(frozen=True)
class RecordedRefusal:
    """One refused submission of a task."""

    lease: LeaseId
    attempt: int
    worker: Agent
    problems: tuple[str, ...]


@dataclass(frozen=True)
class SupersededTask:
    """Revision changed."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit


@dataclass(frozen=True)
class EndedLease:
    """Lease lost."""

    lease: LeaseId
    task: TaskId


@dataclass(frozen=True)
class PlannedUnit:
    unit: Window
    batch: str
    position: int


@dataclass(frozen=True)
class ReviewsPlanned:
    """Planned review counts."""

    new_tasks: int
    unknown_units: int


@dataclass(frozen=True)
class TaskCount:
    kind: TaskKind
    state: TaskState
    count: int


@dataclass(frozen=True)
class Unplanned:
    """Latest revision of a document with non-blank lines in no extract task."""

    document: str
    revision: str
    about: str
    lines: tuple[str, ...]
    planned: frozenset[int]
    """Line numbers in extract tasks that are not superseded."""
    read: datetime
    """The earliest recorded reading of the document at the revision."""

    @property
    def waiting(self) -> tuple[int, ...]:
        """Non-blank line numbers in no extract task."""
        return tuple(
            number for number, line in enumerate(self.lines, start=1) if line.strip() and number not in self.planned
        )


@dataclass(frozen=True)
class OpenBatch:
    batch: str
    kind: TaskKind
    open: int


@dataclass(frozen=True)
class Progress:
    counts: tuple[TaskCount, ...]
    batches: tuple[OpenBatch, ...]
    retry_batches: tuple[OpenBatch, ...]
    failed: tuple[FailedTask, ...]


class CitedLines(Protocol):
    """Lines of one revision."""

    @property
    def document(self) -> str: ...
    @property
    def revision(self) -> str: ...
    @property
    def first_line(self) -> int: ...
    @property
    def last_line(self) -> int: ...


class TaskRow(BaseModel):
    """A row of `task_rows`."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: TaskKind
    document: str
    revision: str
    first_line: int
    last_line: int
    text: str
    about: str
    state: TaskState
    lease: int | None
    worker_name: str | None
    worker_model: str | None
    leased_at: int | None
    attempts: int
    retries: int
    problems: tuple[str, ...] | None
    to_judge: tuple[ParsedClaimId, ...] | None
    accepted: tuple[dict[str, JsonValue], ...] | None


def build_source_unit(document: str, revision: str, first_line: int, last_line: int, text: str) -> SourceUnit:
    lines = tuple(numbered_lines(text)[first_line - 1 : last_line])
    return SourceUnit(document=document, revision=revision, first_line=first_line, lines=lines)


def stored_task(row: TaskRow) -> Task:
    """Raise on corrupt row."""
    task_id = TaskId(row.id)
    unit = build_source_unit(row.document, row.revision, row.first_line, row.last_line, row.text)
    match row.state:
        case TaskState.pending:
            return PendingTask(task_id, row.kind, unit)
        case TaskState.claimed:
            return ClaimedTask(
                task_id,
                row.kind,
                unit,
                row.about,
                stored_lease_id(row),
                stored_worker(row),
                stored_lease(row),
                row.attempts,
                tuple(accepted_claim(entry) for entry in row.accepted or ()),
            )
        case TaskState.judging:
            if row.to_judge is None:
                raise ValueError(f"task {row.id} is judging but lists no claims to judge")
            return JudgingTask(
                task_id, unit, stored_lease_id(row), stored_worker(row), stored_lease(row), row.attempts, row.to_judge
            )
        case TaskState.done:
            return DoneTask(task_id, row.kind, unit)
        case TaskState.failed:
            if row.problems is None:
                raise ValueError(f"task {row.id} failed but records no problems")
            return FailedTask(task_id, row.kind, unit, row.problems, row.kind is TaskKind.extract and row.retries == 0)
        case TaskState.superseded:
            return SupersededTask(task_id, row.kind, unit)
        case _:
            assert_never(row.state)


def accepted_entry(claim: Claim | UnrecognizedFinding) -> dict[str, JsonValue]:
    """An entry of the claims accepted so far, as the task row stores it. An unrecognized finding stays as stored."""
    match claim:
        case Claim():
            return claim.model_dump(mode="json")
        case UnrecognizedFinding(record=record):
            return record
        case _:
            assert_never(claim)


def stored_worker(row: TaskRow) -> Agent:
    if row.worker_name is None or row.worker_model is None:
        raise ValueError(f"task {row.id} is {row.state} but records no worker")
    return Agent(kind="agent", name=row.worker_name, model=row.worker_model)


def stored_lease_id(row: TaskRow) -> LeaseId:
    if row.lease is None:
        raise ValueError(f"task {row.id} is {row.state} but records no lease")
    return LeaseId(row.lease)


def stored_lease(row: TaskRow) -> datetime:
    if row.leased_at is None:
        raise ValueError(f"task {row.id} is {row.state} but records no lease")
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=row.leased_at)


def microseconds(moment: datetime) -> int:
    """Lossless time."""
    if moment.tzinfo is None:
        raise ValueError("the time must carry a time zone")
    return (moment - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def accepted_entries(
    earlier: Sequence[Claim | UnrecognizedFinding], accepted: Sequence[Claim]
) -> list[dict[str, JsonValue]]:
    """The entries of the claims accepted so far, each claim once, by its id, in the order of its first acceptance."""
    seen: set[str] = set()
    entries: list[dict[str, JsonValue]] = []
    for claim in (*earlier, *accepted):
        match claim:
            case Claim(id=claim_id) if claim_id in seen:
                continue
            case Claim(id=claim_id):
                seen.add(claim_id)
            case UnrecognizedFinding():
                pass
            case _:
                assert_never(claim)
        entries.append(accepted_entry(claim))
    return entries


def held_state(task: ClaimedTask | JudgingTask) -> TaskState:
    match task:
        case ClaimedTask():
            return TaskState.claimed
        case JudgingTask():
            return TaskState.judging
        case _:
            assert_never(task)


def reopened_if_superseded(statement: Insert) -> Insert:
    """Superseded task pending again."""
    return statement.on_conflict_do_update(
        index_elements=[orm.Task.document, orm.Task.revision, orm.Task.first_line, orm.Task.last_line, orm.Task.kind],
        set_={
            "state": TaskState.pending,
            "lease": None,
            "worker_name": None,
            "worker_model": None,
            "leased_at": None,
            "attempts": 0,
            "retries": 0,
            "problems": None,
            "to_judge": None,
            "accepted": None,
            "reasoner": statement.excluded.reasoner,
            "batch": statement.excluded.batch,
            "position": statement.excluded.position,
        },
        where=orm.Task.state == TaskState.superseded,
    )


def insert_task(planned: PlannedUnit, kind: TaskKind, reasoner: int | None = None) -> Insert:
    """
    A pending task of the kind on the planned unit, or the superseded one pending again. `reasoner`: the reasoner
    version that plans an infer task.
    """
    unit = planned.unit
    return reopened_if_superseded(
        insert(orm.Task).values(
            kind=kind,
            reasoner=reasoner,
            document=unit.document,
            revision=unit.revision,
            first_line=unit.first_line,
            last_line=unit.last_line,
            batch=planned.batch,
            position=planned.position,
            state=TaskState.pending,
        )
    )


def extract_task_holding(cited: CitedLines) -> Select[int]:
    """First extract task whose unit holds the lines."""
    return (
        select(orm.Task.id)
        .where(
            orm.Task.kind == TaskKind.extract,
            orm.Task.document == cited.document,
            orm.Task.revision == cited.revision,
            orm.Task.first_line <= cited.first_line,
            orm.Task.last_line >= cited.last_line,
        )
        .order_by(orm.Task.id)
        .limit(1)
    )


def build_extract_units_select(document: str, revision: str) -> Select[str, str, int, int, str]:
    """Extract units by line."""
    return (
        select(orm.Task.document, orm.Task.revision, orm.Task.first_line, orm.Task.last_line, orm.Document.text)
        .join(orm.Document, (orm.Document.document == orm.Task.document) & (orm.Document.revision == orm.Task.revision))
        .where(orm.Task.kind == TaskKind.extract, orm.Task.document == document, orm.Task.revision == revision)
        .order_by(orm.Task.first_line)
    )


def insert_review_of(extract_task: int) -> Insert:
    """Pending review task on the extract task's unit."""
    unit_of_extract = select(
        literal(TaskKind.review, orm.Task.kind.type),
        orm.Task.document,
        orm.Task.revision,
        orm.Task.first_line,
        orm.Task.last_line,
        orm.Task.batch,
        orm.Task.position,
        literal(TaskState.pending, orm.Task.state.type),
    ).where(orm.Task.id == extract_task)
    columns = ["kind", "document", "revision", "first_line", "last_line", "batch", "position", "state"]
    return reopened_if_superseded(insert(orm.Task).from_select(columns, unit_of_extract))


def extracted_by(worker: Agent) -> ColumnElement[bool]:
    """Worker held the extract last."""
    extract = aliased(orm.Task, name="extract")
    return (
        select(extract.id)
        .where(
            extract.kind == TaskKind.extract,
            extract.document == orm.Task.document,
            extract.revision == orm.Task.revision,
            extract.first_line == orm.Task.first_line,
            extract.last_line == orm.Task.last_line,
            extract.worker_name == worker.name,
            extract.worker_model == worker.model,
        )
        .exists()
    )


def claimable_task(kind: TaskKind, batch: str, worker: Agent, expired: datetime) -> Select[int]:
    """First pending or expired of the batch."""
    open_task = or_(
        orm.Task.state == TaskState.pending,
        and_(
            orm.Task.state.in_([TaskState.claimed, TaskState.judging]),
            orm.Task.leased_at <= microseconds(expired),
        ),
    )
    match kind:
        case TaskKind.extract:
            conditions = [or_(open_task, and_(retryable(), orm.Task.worker_name != worker.name))]
        case TaskKind.review:
            conditions = [open_task, ~extracted_by(worker)]
        case TaskKind.infer:
            conditions = [open_task]
        case _:
            assert_never(kind)
    return (
        select(orm.Task.id)
        .where(orm.Task.kind == kind, orm.Task.batch == batch, *conditions)
        .order_by(orm.Task.position, orm.Task.id)
        .limit(1)
    )


def held_task(kind: TaskKind, batch: str, worker: Agent, expired: datetime) -> Select[int]:
    """The claimed task of the kind and batch whose lease the worker holds and that is not older than `expired`."""
    return (
        select(orm.Task.id)
        .where(
            orm.Task.kind == kind,
            orm.Task.batch == batch,
            orm.Task.state == TaskState.claimed,
            orm.Task.worker_name == worker.name,
            orm.Task.worker_model == worker.model,
            orm.Task.leased_at > microseconds(expired),
        )
        .order_by(orm.Task.position, orm.Task.id)
        .limit(1)
    )


def lease_task(task_id: TaskId, lease: LeaseId, worker: Agent, now: datetime) -> Update:
    """Release clears claims. A retry gets fresh attempts."""
    failed = orm.Task.state == TaskState.failed
    return (
        update(orm.Task)
        .where(orm.Task.id == task_id)
        .values(
            state=TaskState.claimed,
            lease=lease,
            worker_name=worker.name,
            worker_model=worker.model,
            leased_at=microseconds(now),
            attempts=case((failed, 0), else_=orm.Task.attempts),
            retries=case((failed, orm.Task.retries + 1), else_=orm.Task.retries),
            problems=case((failed, None), else_=orm.Task.problems),
            to_judge=None,
            accepted=case((orm.Task.kind == TaskKind.review, None), else_=orm.Task.accepted),
        )
    )


def task_rows() -> TaskSelect:
    return select(
        orm.Task.id,
        orm.Task.kind,
        orm.Task.document,
        orm.Task.revision,
        orm.Task.first_line,
        orm.Task.last_line,
        orm.Document.text,
        orm.Document.about,
        orm.Task.state,
        orm.Task.lease,
        orm.Task.worker_name,
        orm.Task.worker_model,
        orm.Task.leased_at,
        orm.Task.attempts,
        orm.Task.retries,
        orm.Task.problems,
        orm.Task.to_judge,
        orm.Task.accepted,
    ).join(orm.Document, (orm.Document.document == orm.Task.document) & (orm.Document.revision == orm.Task.revision))


def latest_revisions() -> Subquery:
    """The revision of each document's newest reading."""
    newest = (
        func.row_number()
        .over(partition_by=orm.Reading.document, order_by=(orm.Reading.recorded.desc(), orm.Reading.id.desc()))
        .label("newest")
    )
    readings = select(orm.Reading.document, orm.Reading.revision, newest).subquery()
    return select(readings.c.document, readings.c.revision).where(readings.c.newest == 1).subquery()


def below(document: InstrumentedAttribute[str], folders: Sequence[str]) -> ColumnElement[bool]:
    """The document is in one of the folders."""
    # substr, not like: like ignores case and reads % and _ as patterns.
    return or_(false(), *(func.substr(document, 1, len(folder) + 1) == f"{folder}/" for folder in folders))


def build_agent_documents_select(excluded_folders: Sequence[str]) -> Select[str, str, str, str, str]:
    """
    Latest revisions that an agent reads, outside the excluded folders, with the earliest reading of each revision.
    Oldest reading first, then by document.
    """
    latest = latest_revisions()
    first_read = (
        select(orm.Reading.document, orm.Reading.revision, func.min(orm.Reading.recorded).label("read"))
        .group_by(orm.Reading.document, orm.Reading.revision)
        .subquery()
    )
    return (
        select(orm.Document.document, orm.Document.revision, orm.Document.about, orm.Document.text, first_read.c.read)
        .join(latest, (latest.c.document == orm.Document.document) & (latest.c.revision == orm.Document.revision))
        .join(
            first_read,
            (first_read.c.document == orm.Document.document) & (first_read.c.revision == orm.Document.revision),
        )
        .where(
            orm.Document.reader == Reader.agent,
            orm.Document.text != "",
            ~below(orm.Document.document, excluded_folders),
        )
        .order_by(first_read.c.read, orm.Document.document)
    )


def build_planned_lines_select() -> Select[str, int, int]:
    """Line ranges of the extract tasks on latest revisions that are not superseded."""
    latest = latest_revisions()
    return (
        select(orm.Task.document, orm.Task.first_line, orm.Task.last_line)
        .join(latest, (latest.c.document == orm.Task.document) & (latest.c.revision == orm.Task.revision))
        .where(orm.Task.kind == TaskKind.extract, orm.Task.state != TaskState.superseded)
    )


def unfinished_below(folders: Sequence[str]) -> Select[int]:
    """Open and failed tasks on documents in the folders."""
    return select(orm.Task.id).where(
        or_(open_state(), orm.Task.state == TaskState.failed), below(orm.Task.document, folders)
    )


def task_and_latest_lease(lease: LeaseId) -> Select[int, int | None]:
    """The lease's task and its latest lease."""
    return (
        select(orm.Task.id, orm.Task.lease)
        .join_from(orm.Lease, orm.Task, orm.Task.id == orm.Lease.task)
        .where(orm.Lease.id == lease)
    )


def unchanged(task: ClaimedTask | JudgingTask) -> Update:
    """Optimistic lock."""
    return update(orm.Task).where(
        orm.Task.id == task.id,
        orm.Task.state == held_state(task),
        orm.Task.lease == task.lease,
        orm.Task.leased_at == microseconds(task.leased),
        orm.Task.attempts == task.attempts,
    )


def open_state() -> ColumnElement[bool]:
    return orm.Task.state.in_([TaskState.pending, TaskState.claimed, TaskState.judging])


def retryable() -> ColumnElement[bool]:
    """Failed extract with its retry left."""
    return and_(orm.Task.state == TaskState.failed, orm.Task.kind == TaskKind.extract, orm.Task.retries == 0)


def supersede_other_revisions(document: str, revision: str) -> Update:
    """End unfinished tasks of other revisions of the document."""
    return (
        update(orm.Task)
        .where(
            orm.Task.document == document,
            orm.Task.revision != revision,
            or_(open_state(), retryable()),
        )
        .values(state=TaskState.superseded, to_judge=None)
    )


def supersede_revision(document: str, revision: str) -> Update:
    """End every task of the revision of the document, done and failed tasks included."""
    return (
        update(orm.Task)
        .where(orm.Task.document == document, orm.Task.revision == revision, orm.Task.state != TaskState.superseded)
        .values(state=TaskState.superseded, to_judge=None)
    )


def on_latest_revision() -> ColumnElement[bool]:
    """The task's revision is its document's latest."""
    latest = latest_revisions()
    return (
        orm.Task.revision == select(latest.c.revision).where(latest.c.document == orm.Task.document).scalar_subquery()
    )


def reopen_done_extracts(documents: Sequence[str], batch: str) -> Update:
    """Done extract tasks on the latest revisions of the documents wait again, in one batch."""
    return (
        update(orm.Task)
        .where(
            orm.Task.kind == TaskKind.extract,
            orm.Task.state == TaskState.done,
            orm.Task.document.in_(documents),
            on_latest_revision(),
        )
        .values(
            state=TaskState.pending,
            lease=None,
            worker_name=None,
            worker_model=None,
            leased_at=None,
            attempts=0,
            retries=0,
            problems=None,
            to_judge=None,
            accepted=None,
            batch=batch,
        )
    )


def reopen_extracts(task_ids: Sequence[int]) -> Update:
    """The done extract tasks wait again, each in its own batch."""
    return (
        update(orm.Task)
        .where(orm.Task.id.in_(task_ids), orm.Task.kind == TaskKind.extract, orm.Task.state == TaskState.done)
        .values(
            state=TaskState.pending,
            lease=None,
            worker_name=None,
            worker_model=None,
            leased_at=None,
            attempts=0,
            retries=0,
            problems=None,
            to_judge=None,
            accepted=None,
        )
    )


def supersede_done_reviews(documents: Sequence[str]) -> Update:
    """Done review tasks on the latest revisions of the documents can be planned again."""
    return (
        update(orm.Task)
        .where(
            orm.Task.kind == TaskKind.review,
            orm.Task.state == TaskState.done,
            orm.Task.document.in_(documents),
            on_latest_revision(),
        )
        .values(state=TaskState.superseded)
    )


def dropped_problems(dropped: Sequence[str]) -> dict[str, list[str]]:
    """Keep earlier problems when nothing dropped."""
    return {"problems": list(dropped)} if dropped else {}


def insert_match(home: str, pattern: str, document: str) -> Insert:
    """Skip known matches."""
    return insert(orm.SourceMatch).values(home=home, pattern=pattern, document=document).on_conflict_do_nothing()


class LedgerTransaction:
    """Caller commits. Stale task raises."""

    def __init__(self, connection: Connection, settings: AtlasSettings) -> None:
        self.connection = connection
        self.settings = settings

    def plan_extracts(self, planned: Iterable[PlannedUnit]) -> int:
        """Count of new and reopened tasks."""
        return sum(self.connection.execute(insert_task(item, TaskKind.extract)).rowcount for item in planned)

    def plan_inferences(self, planned: Iterable[PlannedUnit], reasoner: int) -> int:
        """
        An infer task on each planned unit that has none, or whose task a newer reading ended, or whose task another
        reasoner version planned: that task ends as superseded first. Count of new and reopened tasks.
        """
        count = 0
        for item in planned:
            self.connection.execute(
                update(orm.Task)
                .where(
                    orm.Task.kind == TaskKind.infer,
                    orm.Task.document == item.unit.document,
                    orm.Task.revision == item.unit.revision,
                    orm.Task.state != TaskState.superseded,
                    orm.Task.reasoner.is_distinct_from(reasoner),
                )
                .values(state=TaskState.superseded, to_judge=None)
            )
            count += self.connection.execute(insert_task(item, TaskKind.infer, reasoner)).rowcount
        return count

    def unplanned(self, excluded_folders: Sequence[str]) -> list[Unplanned]:
        """Documents with waiting lines, outside the excluded folders, the oldest reading first, then by document."""
        planned: defaultdict[str, set[int]] = defaultdict(set)
        for document, first_line, last_line in self.connection.execute(build_planned_lines_select()):
            planned[document].update(range(first_line, last_line + 1))
        found = (
            Unplanned(
                document,
                revision,
                about,
                tuple(numbered_lines(text)),
                frozenset(planned[document]),
                datetime.fromisoformat(read),
            )
            for document, revision, about, text, read in self.connection.execute(
                build_agent_documents_select(excluded_folders)
            )
        )
        return [unplanned for unplanned in found if unplanned.waiting]

    def has_open_tasks(self) -> bool:
        """Pending, claimed or judging."""
        return bool(self.connection.scalar(select(select(orm.Task.id).where(open_state()).exists())))

    def has_open_extracts(self) -> bool:
        """Extract tasks that are pending, claimed or judging."""
        return bool(
            self.connection.scalar(
                select(select(orm.Task.id).where(orm.Task.kind == TaskKind.extract, open_state()).exists())
            )
        )

    def has_open_tasks_below(self, folders: Sequence[str]) -> bool:
        """Open tasks on documents in the folders."""
        return bool(
            self.connection.scalar(
                select(select(orm.Task.id).where(open_state(), below(orm.Task.document, folders)).exists())
            )
        )

    def delete_tasks_below(self, folders: Sequence[str]) -> int:
        """Delete every task, in any state, on documents in the folders, with its leases. The count of tasks."""
        tasks = select(orm.Task.id).where(below(orm.Task.document, folders))
        self.connection.execute(delete(orm.Refusal).where(orm.Refusal.task.in_(tasks)))
        self.connection.execute(delete(orm.Lease).where(orm.Lease.task.in_(tasks)))
        return self.connection.execute(delete(orm.Task).where(orm.Task.id.in_(tasks))).rowcount

    def delete_unfinished_below(self, folders: Sequence[str]) -> int:
        """
        Delete the open and failed tasks on documents in the folders, with their leases. Their lines wait for a plan
        again. Done and superseded tasks stay. Returns the count of deleted tasks.
        """
        unfinished = unfinished_below(folders)
        self.connection.execute(delete(orm.Refusal).where(orm.Refusal.task.in_(unfinished)))
        self.connection.execute(delete(orm.Lease).where(orm.Lease.task.in_(unfinished)))
        return self.connection.execute(delete(orm.Task).where(orm.Task.id.in_(unfinished))).rowcount

    def requeue_failed(self, folders: Sequence[str], task_ids: Sequence[TaskId] = ()) -> int:
        """
        Failed tasks on the latest revisions of documents in the folders wait again in their batches, with fresh
        attempts and their retry. `task_ids`: only these; empty means every failed task. Claims and the refusal
        records stay. Returns the count of requeued tasks.
        """
        chosen = (orm.Task.id.in_(list(task_ids)),) if task_ids else ()
        return self.connection.execute(
            update(orm.Task)
            .where(orm.Task.state == TaskState.failed, below(orm.Task.document, folders), on_latest_revision(), *chosen)
            .values(
                state=TaskState.pending,
                lease=None,
                worker_name=None,
                worker_model=None,
                leased_at=None,
                attempts=0,
                retries=0,
                problems=None,
                to_judge=None,
                accepted=None,
            )
        ).rowcount

    def refusals(self, task_id: TaskId) -> tuple[RecordedRefusal, ...]:
        """The task's refused submissions, oldest first."""
        return tuple(
            RecordedRefusal(
                lease=LeaseId(row.lease),
                attempt=row.attempt,
                worker=Agent(kind="agent", name=row.worker_name, model=row.worker_model),
                problems=tuple(row.problems),
            )
            for row in self.connection.execute(
                select(
                    orm.Refusal.lease,
                    orm.Refusal.attempt,
                    orm.Refusal.worker_name,
                    orm.Refusal.worker_model,
                    orm.Refusal.problems,
                )
                .where(orm.Refusal.task == task_id)
                .order_by(orm.Refusal.id)
            )
        )

    def reopen(self, documents: Sequence[str], batch: str) -> tuple[int, int]:
        """
        Extract the done units of the documents' latest revisions again, in the batch. Their done reviews can be
        planned again. Returns the counts of reopened extract tasks and of their lines.
        """
        listed = sorted(set(documents))
        spans = self.connection.execute(
            select(orm.Task.first_line, orm.Task.last_line).where(
                orm.Task.kind == TaskKind.extract,
                orm.Task.state == TaskState.done,
                orm.Task.document.in_(listed),
                on_latest_revision(),
            )
        ).all()
        self.connection.execute(reopen_done_extracts(listed, batch))
        self.connection.execute(supersede_done_reviews(listed))
        return len(spans), sum(last - first + 1 for first, last in spans)

    def reopen_naming(self, changed: Mapping[str, Sequence[str]]) -> tuple[int, int]:
        """
        Extract again the done units, on the latest revisions of their documents, whose lines name one of the
        identifiers given for the folder that holds the document. The empty identifier, the system of the repo,
        reopens the done units of the folder that hold a claim that rests on it, or a gap with cause
        `unknown_connection` that names no connection. Each waits in its own batch, and the done reviews of its
        document can be planned again. Returns the counts of reopened extract tasks and of their lines.
        """
        resting = self.resting_on_repo_system()
        done = self.connection.execute(
            select(orm.Task.id, orm.Task.document, orm.Task.first_line, orm.Task.last_line, orm.Document.text)
            .join(
                orm.Document,
                and_(orm.Document.document == orm.Task.document, orm.Document.revision == orm.Task.revision),
            )
            .where(orm.Task.kind == TaskKind.extract, orm.Task.state == TaskState.done, on_latest_revision())
        ).all()
        naming = [
            (task, document, last - first + 1)
            for task, document, first, last, text in done
            if any(
                task in resting
                if not identifier
                else names_identifier(numbered_lines(text)[first - 1 : last], identifier)
                for folder, identifiers in changed.items()
                if document.startswith(f"{folder}/")
                for identifier in identifiers
            )
        ]
        if naming:
            self.connection.execute(reopen_extracts([task for task, _, _ in naming]))
            self.connection.execute(supersede_done_reviews(sorted({document for _, document, _ in naming})))
        return len(naming), sum(lines for _, _, lines in naming)

    def resting_on_repo_system(self) -> frozenset[int]:
        """
        The done extract tasks that hold a claim that took the system of its repo, or a gap with cause
        `unknown_connection` that took no connection from the map.
        """
        cited = and_(
            orm.Claim.document == orm.Task.document,
            orm.Claim.revision == orm.Task.revision,
            orm.Claim.first_line >= orm.Task.first_line,
            orm.Claim.last_line <= orm.Task.last_line,
        )
        took_repo_system = (
            select(orm.Assumption.claim).where(orm.Assumption.claim == orm.Claim.id, orm.Assumption.identifier == "")
        ).exists()
        unnamed_gap = and_(
            select(orm.Gap.claim).where(orm.Gap.claim == orm.Claim.id, orm.Gap.cause == "unknown_connection").exists(),
            ~select(orm.Assumption.claim).where(orm.Assumption.claim == orm.Claim.id).exists(),
        )
        return frozenset(
            self.connection.scalars(
                select(orm.Task.id)
                .join(orm.Claim, cited)
                .where(
                    orm.Task.kind == TaskKind.extract,
                    orm.Task.state == TaskState.done,
                    or_(took_repo_system, unnamed_gap),
                )
                .distinct()
            )
        )

    def open_batches(self) -> frozenset[str]:
        return frozenset(self.connection.scalars(select(orm.Task.batch).where(open_state()).distinct()))

    def plan_reviews(self, passages: Iterable[CitedLines]) -> ReviewsPlanned:
        """One review per unit."""
        new_tasks = 0
        unknown_units = 0
        for passage in passages:
            found = self.connection.execute(extract_task_holding(passage)).scalar_one_or_none()
            if found is None:
                unknown_units += 1
                continue
            new_tasks += self.connection.execute(insert_review_of(found)).rowcount
        return ReviewsPlanned(new_tasks, unknown_units)

    def extract_units(self, document: str, revision: str) -> tuple[SourceUnit, ...]:
        """Extract units of one revision."""
        return tuple(
            build_source_unit(*row) for row in self.connection.execute(build_extract_units_select(document, revision))
        )

    def claim_next(self, kind: TaskKind, batch: str, worker: Agent, now: datetime) -> ClaimedTask | None:
        """Never review own extract."""
        found = self.connection.execute(
            claimable_task(kind, batch, worker, now - self.settings.lease)
        ).scalar_one_or_none()
        if found is None:
            return None
        task_id = TaskId(found)
        lease = LeaseId(
            self.connection.execute(insert(orm.Lease).values(task=task_id).returning(orm.Lease.id)).scalar_one()
        )
        self.connection.execute(lease_task(task_id, lease, worker, now))
        match self.task(task_id):
            case ClaimedTask() as claimed:
                return claimed
            case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | SupersededTask() as other:
                raise ValueError(f"task {other.id} was claimed but reads as {type(other).__name__}")
            case _ as unreachable:
                assert_never(unreachable)

    def held_by(self, kind: TaskKind, batch: str, worker: Agent, now: datetime) -> ClaimedTask | None:
        """
        The claimed task of the kind and batch that the worker holds under a lease within the lease time, with its
        lease as it is. None: the worker holds none.
        """
        found = self.connection.execute(held_task(kind, batch, worker, now - self.settings.lease)).scalar_one_or_none()
        if found is None:
            return None
        match self.task(TaskId(found)):
            case ClaimedTask() as held:
                return held
            case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | SupersededTask() as other:
                raise ValueError(f"task {other.id} is held but reads as {type(other).__name__}")
            case _ as unreachable:
                assert_never(unreachable)

    def task(self, task_id: TaskId) -> Task:
        """Raises `KeyError` for an unknown id."""
        row = self.connection.execute(task_rows().where(orm.Task.id == task_id)).one_or_none()
        if row is None:
            raise KeyError(f"no task {task_id}")
        return stored_task(TaskRow.model_validate(row))

    def task_of_lease(self, lease: LeaseId) -> Task | EndedLease:
        """Raises KeyError."""
        row = self.connection.execute(task_and_latest_lease(lease)).one_or_none()
        if row is None:
            raise KeyError(f"no lease {lease}")
        task_id, latest = row
        if latest != lease:
            return EndedLease(lease, TaskId(task_id))
        return self.task(TaskId(task_id))

    def refuse(
        self, task: ClaimedTask | JudgingTask, problems: tuple[str, ...], accepted: Sequence[Claim] = ()
    ) -> ClaimedTask | JudgingTask | FailedTask:
        """Record a refusal and the claims accepted beside it. The last attempt fails the task."""
        attempts = task.attempts + 1
        state = TaskState.failed if attempts >= self.settings.max_attempts else held_state(task)
        match task:
            case ClaimedTask():
                kept = {"accepted": accepted_entries(task.accepted, accepted)}
            case JudgingTask():
                kept = {}
            case _:
                assert_never(task)
        self.change(task, unchanged(task).values(state=state, attempts=attempts, problems=list(problems), **kept))
        self.connection.execute(
            insert(orm.Refusal).values(
                task=task.id,
                lease=task.lease,
                attempt=attempts,
                worker_name=task.worker.name,
                worker_model=task.worker.model,
                problems=list(problems),
            )
        )
        match self.task(task.id):
            case ClaimedTask() | JudgingTask() | FailedTask() as refused:
                return refused
            case PendingTask() | DoneTask() | SupersededTask() as other:
                raise ValueError(f"task {other.id} was refused but reads as {type(other).__name__}")
            case _ as unreachable:
                assert_never(unreachable)

    def keep(self, task: ClaimedTask, accepted: Sequence[Claim]) -> None:
        """Record the claims accepted while the task stays open, without an attempt."""
        self.change(task, unchanged(task).values(accepted=accepted_entries(task.accepted, accepted)))

    def start_judging(
        self, task: ClaimedTask, to_judge: tuple[ClaimId, ...], now: datetime, dropped: Sequence[str] = ()
    ) -> JudgingTask:
        """Restarts the lease. `dropped`: problems of findings left out."""
        if task.kind is not TaskKind.review:
            raise ValueError(f"task {task.id} is an {task.kind} task; only a review task judges claims")
        if not to_judge:
            raise ValueError(f"task {task.id} has no claims to judge; complete it instead")
        self.change(
            task,
            unchanged(task).values(
                state=TaskState.judging,
                leased_at=microseconds(now),
                to_judge=list(to_judge),
                accepted=None,
                **dropped_problems(dropped),
            ),
        )
        return JudgingTask(task.id, task.unit, task.lease, task.worker, now, task.attempts, to_judge)

    def complete(self, task: ClaimedTask | JudgingTask, dropped: Sequence[str] = ()) -> None:
        """Keep worker. `dropped`: problems of findings left out."""
        self.change(
            task,
            unchanged(task).values(state=TaskState.done, to_judge=None, accepted=None, **dropped_problems(dropped)),
        )

    def supersede(self, document: str, revision: str) -> int:
        """End tasks of other revisions."""
        return self.connection.execute(supersede_other_revisions(document, revision)).rowcount

    def read_again(self, document: str, revision: str) -> int:
        """End the tasks of the revision, so that a plan names its units again for a newer reader."""
        return self.connection.execute(supersede_revision(document, revision)).rowcount

    def earlier_matches(self, home: str, found: Mapping[str, Iterable[str]]) -> frozenset[str]:
        """Earlier matches. Record new."""
        earlier = frozenset(
            self.connection.scalars(
                select(orm.SourceMatch.document).where(
                    orm.SourceMatch.home == home, orm.SourceMatch.pattern.in_(list(found))
                )
            )
        )
        for pattern, documents in found.items():
            for document in documents:
                self.connection.execute(insert_match(home, pattern, document))
        return earlier

    def progress(self) -> Progress:
        counts = tuple(
            TaskCount(TaskKind(kind), TaskState(state), count)
            for kind, state, count in self.connection.execute(
                select(orm.Task.kind, orm.Task.state, func.count())
                .group_by(orm.Task.kind, orm.Task.state)
                .order_by(orm.Task.kind, orm.Task.state)
            )
        )
        batches, retry_batches = (
            tuple(
                OpenBatch(batch, TaskKind(kind), count)
                for batch, kind, count in self.connection.execute(
                    select(orm.Task.batch, orm.Task.kind, func.count())
                    .where(condition)
                    .group_by(orm.Task.batch, orm.Task.kind)
                    .order_by(orm.Task.kind, orm.Task.batch)
                )
            )
            for condition in (open_state(), retryable())
        )
        failed: list[FailedTask] = []
        failed_rows = task_rows().where(orm.Task.state == TaskState.failed).order_by(orm.Task.id)
        for row in self.connection.execute(failed_rows):
            match stored_task(TaskRow.model_validate(row)):
                case FailedTask() as failed_task:
                    failed.append(failed_task)
                case PendingTask() | ClaimedTask() | JudgingTask() | DoneTask() | SupersededTask() as other:
                    raise ValueError(f"task {other.id} is listed as failed but reads as {type(other).__name__}")
                case _ as unreachable:
                    assert_never(unreachable)
        return Progress(counts, batches, retry_batches, tuple(failed))

    def change(self, task: ClaimedTask | JudgingTask, statement: Update) -> None:
        """Raise on no match."""
        if self.connection.execute(statement).rowcount != 1:
            raise ValueError(f"task {task.id} changed since it was read")


@dataclass(frozen=True)
class Ledger:
    settings: AtlasSettings

    def transaction(self, connection: Connection) -> LedgerTransaction:
        """Needs writer transaction."""
        return LedgerTransaction(connection, self.settings)
