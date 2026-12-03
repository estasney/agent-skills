"""Task ledger. Pure builders. LedgerTransaction runs them."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import NewType, Protocol, assert_never

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    Update,
    and_,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import Insert, insert
from sqlalchemy.orm import aliased

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import ClaimId, ParsedClaimId
from agent_skills_mcp.atlas.claims import Agent
from agent_skills_mcp.atlas.units import SourceUnit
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
    list[str],
    str,
    str,
    int | None,
    str | None,
    str | None,
    int | None,
    int,
    list[str] | None,
    list[str] | None,
]
"""The columns of `TaskRow`, in its order."""

type Task = PendingTask | ClaimedTask | JudgingTask | DoneTask | FailedTask | SupersededTask


class TaskKind(StrEnum):
    extract = "extract"
    review = "review"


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
    """Held until the lease ends. `attempts` counts refused submissions."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit
    about: str
    lease: LeaseId
    worker: Agent
    leased: datetime
    attempts: int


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
    """No attempt left. `problems` from the last refusal."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit
    problems: tuple[str, ...]


@dataclass(frozen=True)
class SupersededTask:
    """The document changed revision before the task ended."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit


@dataclass(frozen=True)
class EndedLease:
    """A later lease exists. Submissions are refused."""

    lease: LeaseId
    task: TaskId


@dataclass(frozen=True)
class PlannedUnit:
    """A unit to extract and the key its document is about."""

    unit: SourceUnit
    about: str


@dataclass(frozen=True)
class ReviewsPlanned:
    """`unknown_units` counts passages with no unit in this ledger."""

    new_tasks: int
    unknown_units: int


@dataclass(frozen=True)
class TaskCount:
    kind: TaskKind
    state: TaskState
    count: int


@dataclass(frozen=True)
class Progress:
    counts: tuple[TaskCount, ...]
    failed: tuple[FailedTask, ...]


class CitedLines(Protocol):
    """Lines of one document at one revision."""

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
    lines: tuple[str, ...]
    about: str
    state: TaskState
    lease: int | None
    worker_name: str | None
    worker_model: str | None
    leased_at: int | None
    attempts: int
    problems: tuple[str, ...] | None
    to_judge: tuple[ParsedClaimId, ...] | None


def stored_task(row: TaskRow) -> Task:
    """Raises on a corrupt row."""
    task_id = TaskId(row.id)
    unit = SourceUnit(document=row.document, revision=row.revision, first_line=row.first_line, lines=row.lines)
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
            return FailedTask(task_id, row.kind, unit, row.problems)
        case TaskState.superseded:
            return SupersededTask(task_id, row.kind, unit)
        case _:
            assert_never(row.state)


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
    """Whole microseconds since the epoch."""
    if moment.tzinfo is None:
        raise ValueError("the time must carry a time zone")
    return (moment - datetime(1970, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1)


def held_state(task: ClaimedTask | JudgingTask) -> TaskState:
    match task:
        case ClaimedTask():
            return TaskState.claimed
        case JudgingTask():
            return TaskState.judging
        case _:
            assert_never(task)


def reopened_if_superseded(statement: Insert) -> Insert:
    """One task per unit and kind. A superseded task is pending again."""
    return statement.on_conflict_do_update(
        index_elements=[orm.Task.document, orm.Task.revision, orm.Task.first_line, orm.Task.last_line, orm.Task.kind],
        set_={
            "state": TaskState.pending,
            "lease": None,
            "worker_name": None,
            "worker_model": None,
            "leased_at": None,
            "attempts": 0,
            "problems": None,
            "to_judge": None,
        },
        where=orm.Task.state == TaskState.superseded,
    )


def insert_extract(planned: PlannedUnit) -> Insert:
    unit = planned.unit
    return reopened_if_superseded(
        insert(orm.Task).values(
            kind=TaskKind.extract,
            document=unit.document,
            revision=unit.revision,
            first_line=unit.first_line,
            last_line=unit.last_line,
            lines=list(unit.lines),
            about=planned.about,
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


def extract_units_of(document: str, revision: str) -> Select[str, str, int, list[str]]:
    """Extract units of one revision, by line."""
    return (
        select(orm.Task.document, orm.Task.revision, orm.Task.first_line, orm.Task.lines)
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
        orm.Task.lines,
        orm.Task.about,
        literal(TaskState.pending, orm.Task.state.type),
    ).where(orm.Task.id == extract_task)
    columns = ["kind", "document", "revision", "first_line", "last_line", "lines", "about", "state"]
    return reopened_if_superseded(insert(orm.Task).from_select(columns, unit_of_extract))


def extracted_by(worker: Agent) -> ColumnElement[bool]:
    """The worker, by name and model, held the unit's extract task last."""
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


def claimable_task(kind: TaskKind, worker: Agent, expired: datetime) -> Select[int]:
    """Oldest pending or expired task of the kind."""
    open_task = or_(
        orm.Task.state == TaskState.pending,
        and_(
            orm.Task.state.in_([TaskState.claimed, TaskState.judging]),
            orm.Task.leased_at <= microseconds(expired),
        ),
    )
    match kind:
        case TaskKind.extract:
            conditions = [open_task]
        case TaskKind.review:
            conditions = [open_task, ~extracted_by(worker)]
        case _:
            assert_never(kind)
    return select(orm.Task.id).where(orm.Task.kind == kind, *conditions).order_by(orm.Task.id).limit(1)


def lease_task(task_id: TaskId, lease: LeaseId, worker: Agent, now: datetime) -> Update:
    """Clears the claims to judge on re-lease."""
    return (
        update(orm.Task)
        .where(orm.Task.id == task_id)
        .values(
            state=TaskState.claimed,
            lease=lease,
            worker_name=worker.name,
            worker_model=worker.model,
            leased_at=microseconds(now),
            to_judge=None,
        )
    )


def task_rows() -> TaskSelect:
    return select(
        orm.Task.id,
        orm.Task.kind,
        orm.Task.document,
        orm.Task.revision,
        orm.Task.first_line,
        orm.Task.lines,
        orm.Task.about,
        orm.Task.state,
        orm.Task.lease,
        orm.Task.worker_name,
        orm.Task.worker_model,
        orm.Task.leased_at,
        orm.Task.attempts,
        orm.Task.problems,
        orm.Task.to_judge,
    )


def task_and_latest_lease(lease: LeaseId) -> Select[int, int | None]:
    """The lease's task and its latest lease."""
    return (
        select(orm.Task.id, orm.Task.lease)
        .join_from(orm.Lease, orm.Task, orm.Task.id == orm.Lease.task)
        .where(orm.Lease.id == lease)
    )


def unchanged(task: ClaimedTask | JudgingTask) -> Update:
    """Optimistic update: matches only an unchanged task."""
    return update(orm.Task).where(
        orm.Task.id == task.id,
        orm.Task.state == held_state(task),
        orm.Task.lease == task.lease,
        orm.Task.leased_at == microseconds(task.leased),
        orm.Task.attempts == task.attempts,
    )


def supersede_other_revisions(document: str, revision: str) -> Update:
    """End unfinished tasks of other revisions of the document."""
    return (
        update(orm.Task)
        .where(
            orm.Task.document == document,
            orm.Task.revision != revision,
            orm.Task.state.in_([TaskState.pending, TaskState.claimed, TaskState.judging]),
        )
        .values(state=TaskState.superseded, to_judge=None)
    )


def insert_match(home: str, pattern: str, document: str) -> Insert:
    """Skip known matches."""
    return insert(orm.SourceMatch).values(home=home, pattern=pattern, document=document).on_conflict_do_nothing()


class LedgerTransaction:
    """
    Ledger operations in the caller's immediate write transaction. Stage changes raise `ValueError` on a changed task.
    """

    def __init__(self, connection: Connection, settings: AtlasSettings) -> None:
        self.connection = connection
        self.settings = settings

    def plan_extracts(self, planned: Iterable[PlannedUnit]) -> int:
        """Count of new and reopened tasks."""
        return sum(self.connection.execute(insert_extract(item)).rowcount for item in planned)

    def plan_reviews(self, passages: Iterable[CitedLines]) -> ReviewsPlanned:
        """One review per extract unit holding a passage."""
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
            SourceUnit(document=document, revision=revision, first_line=first_line, lines=tuple(lines))
            for document, revision, first_line, lines in self.connection.execute(extract_units_of(document, revision))
        )

    def claim_next(self, kind: TaskKind, worker: Agent, now: datetime) -> ClaimedTask | None:
        """Oldest claimable task of the kind, never a review of the worker's own extract."""
        found = self.connection.execute(claimable_task(kind, worker, now - self.settings.lease)).scalar_one_or_none()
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

    def task(self, task_id: TaskId) -> Task:
        """Raises `KeyError` for an unknown id."""
        row = self.connection.execute(task_rows().where(orm.Task.id == task_id)).one_or_none()
        if row is None:
            raise KeyError(f"no task {task_id}")
        return stored_task(TaskRow.model_validate(row))

    def task_of_lease(self, lease: LeaseId) -> Task | EndedLease:
        """The task while the lease is its latest. Raises `KeyError` for an unknown lease."""
        row = self.connection.execute(task_and_latest_lease(lease)).one_or_none()
        if row is None:
            raise KeyError(f"no lease {lease}")
        task_id, latest = row
        if latest != lease:
            return EndedLease(lease, TaskId(task_id))
        return self.task(TaskId(task_id))

    def refuse(
        self, task: ClaimedTask | JudgingTask, problems: tuple[str, ...]
    ) -> ClaimedTask | JudgingTask | FailedTask:
        """Record a refusal. The last attempt fails the task."""
        attempts = task.attempts + 1
        state = TaskState.failed if attempts >= self.settings.max_attempts else held_state(task)
        self.change(task, unchanged(task).values(state=state, attempts=attempts, problems=list(problems)))
        match self.task(task.id):
            case ClaimedTask() | JudgingTask() | FailedTask() as refused:
                return refused
            case PendingTask() | DoneTask() | SupersededTask() as other:
                raise ValueError(f"task {other.id} was refused but reads as {type(other).__name__}")
            case _ as unreachable:
                assert_never(unreachable)

    def start_judging(self, task: ClaimedTask, to_judge: tuple[ClaimId, ...], now: datetime) -> JudgingTask:
        """Restarts the lease."""
        if task.kind is not TaskKind.review:
            raise ValueError(f"task {task.id} is an {task.kind} task; only a review task judges claims")
        if not to_judge:
            raise ValueError(f"task {task.id} has no claims to judge; complete it instead")
        self.change(
            task,
            unchanged(task).values(state=TaskState.judging, leased_at=microseconds(now), to_judge=list(to_judge)),
        )
        return JudgingTask(task.id, task.unit, task.lease, task.worker, now, task.attempts, to_judge)

    def complete(self, task: ClaimedTask | JudgingTask) -> None:
        """Keeps the worker so it never reviews its own unit."""
        self.change(task, unchanged(task).values(state=TaskState.done, to_judge=None))

    def supersede(self, document: str, revision: str) -> int:
        """End tasks of other revisions. Returns the count."""
        return self.connection.execute(supersede_other_revisions(document, revision)).rowcount

    def earlier_matches(self, home: str, found: Mapping[str, Iterable[str]]) -> frozenset[str]:
        """Earlier matches of these patterns on the home. Records the new ones."""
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
        return Progress(counts, tuple(failed))

    def change(self, task: ClaimedTask | JudgingTask, statement: Update) -> None:
        """Run an `unchanged` update. Raises on no match."""
        if self.connection.execute(statement).rowcount != 1:
            raise ValueError(f"task {task.id} changed since it was read")


@dataclass(frozen=True)
class Ledger:
    settings: AtlasSettings

    def transaction(self, connection: Connection) -> LedgerTransaction:
        """
        `connection` must be in a transaction of `AtlasDatabase.writer`. Record and index writes for a task change go in
        it.
        """
        return LedgerTransaction(connection, self.settings)
