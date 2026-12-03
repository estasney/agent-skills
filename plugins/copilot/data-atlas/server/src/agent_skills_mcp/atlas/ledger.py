"""
The task ledger of one atlas: which units of source wait for an agent, which agent holds them, and how they ended.

The ledger keeps the text of each unit, so a worker and its verifier read the same lines even after the file
changed. Its tables are in the database of the atlas directory, beside the index. They are local state and are
not committed.

The statement builders below are pure: they return statements and run nothing. `LedgerTransaction` runs them on
the caller's connection and maps the rows to the stage types. They stay in this module because they need the
stage types, and the stage types are the ledger's public interface.
"""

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
from sqlalchemy.sql.dml import ReturningInsert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import ClaimId, ParsedClaimId
from agent_skills_mcp.atlas.claims import Agent
from agent_skills_mcp.atlas.submission import SourceUnit

TaskId = NewType("TaskId", int)
LeaseId = NewType("LeaseId", int)
"""Identifies one claim of a task by one worker. The worker submits with it, so a later claim of the task ends it."""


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
    """
    A worker holds the task until its lease ends. `about` is the key of the thing that the unit's document is
    about. `attempts` counts the refused submissions of the task.
    """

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
    """A review task whose verifier must judge the claims it did not reproduce."""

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
    """The last submission was refused and no attempt remains. `problems` are the reasons of that refusal."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit
    problems: tuple[str, ...]


@dataclass(frozen=True)
class SupersededTask:
    """The document was seen at another revision before the task ended, so the task ended without a result."""

    id: TaskId
    kind: TaskKind
    unit: SourceUnit


type Task = PendingTask | ClaimedTask | JudgingTask | DoneTask | FailedTask | SupersededTask


@dataclass(frozen=True)
class EndedLease:
    """Another worker claimed the task after this lease ended, so a submission under this lease is refused."""

    lease: LeaseId
    task: TaskId


@dataclass(frozen=True)
class PlannedUnit:
    """A unit to extract and the key of the thing that its document is about."""

    unit: SourceUnit
    about: str


@dataclass(frozen=True)
class ReviewsPlanned:
    """`unknown_units` counts passages whose unit is not in this ledger, for example after the ledger was deleted."""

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
    """Lines of one document at one revision, such as a passage or a window that the index reports."""

    @property
    def document(self) -> str: ...
    @property
    def revision(self) -> str: ...
    @property
    def first_line(self) -> int: ...
    @property
    def last_line(self) -> int: ...


class TaskRow(BaseModel):
    """One row that `task_rows` selects. Its field names are the column names."""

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
    """A row whose state lacks a field that the state needs is a corrupt ledger, so it raises."""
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
    """Whole microseconds since the epoch, so that a stored time compares equal to the time it was made from."""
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
    """
    A unit that already has a task of the kind gets no second one. A superseded task of the unit is pending again,
    because its document is back at the unit's revision and the unit has no result.
    """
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
    """The first extract task whose unit holds the cited lines."""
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
    """The units of the extract tasks of one revision of a document, in the order of their lines."""
    return (
        select(orm.Task.document, orm.Task.revision, orm.Task.first_line, orm.Task.lines)
        .where(orm.Task.kind == TaskKind.extract, orm.Task.document == document, orm.Task.revision == revision)
        .order_by(orm.Task.first_line)
    )


def insert_review_of(extract_task: int) -> Insert:
    """A pending review task on the unit of the extract task."""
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
    """True for a task whose unit has an extract task that the worker, by name and model, held last."""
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
    """The oldest task of the kind that is pending or whose lease started at or before `expired`."""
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


def insert_lease(task_id: TaskId) -> ReturningInsert[int]:
    return insert(orm.Lease).values(task=task_id).returning(orm.Lease.id)


def lease_task(task_id: TaskId, lease: LeaseId, worker: Agent, now: datetime) -> Update:
    """A judging task that is leased again starts its review again, so its claims to judge are cleared."""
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


def task_rows() -> TaskSelect:
    """Every column that `TaskRow` reads."""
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


def task_with_id(task_id: TaskId) -> TaskSelect:
    return task_rows().where(orm.Task.id == task_id)


def failed_tasks() -> TaskSelect:
    return task_rows().where(orm.Task.state == TaskState.failed).order_by(orm.Task.id)


def task_and_latest_lease(lease: LeaseId) -> Select[int, int | None]:
    """The task of the lease and the latest lease of that task."""
    return (
        select(orm.Task.id, orm.Task.lease)
        .join_from(orm.Lease, orm.Task, orm.Task.id == orm.Lease.task)
        .where(orm.Lease.id == lease)
    )


def unchanged(task: ClaimedTask | JudgingTask) -> Update:
    """Updates the task only if its stage, lease, lease time and attempts are still as the caller read them."""
    return update(orm.Task).where(
        orm.Task.id == task.id,
        orm.Task.state == held_state(task),
        orm.Task.lease == task.lease,
        orm.Task.leased_at == microseconds(task.leased),
        orm.Task.attempts == task.attempts,
    )


def supersede_other_revisions(document: str, revision: str) -> Update:
    """Ends each unfinished task of the document whose unit has another revision."""
    return (
        update(orm.Task)
        .where(
            orm.Task.document == document,
            orm.Task.revision != revision,
            orm.Task.state.in_([TaskState.pending, TaskState.claimed, TaskState.judging]),
        )
        .values(state=TaskState.superseded, to_judge=None)
    )


def task_counts() -> Select[str, str, int]:
    return (
        select(orm.Task.kind, orm.Task.state, func.count())
        .group_by(orm.Task.kind, orm.Task.state)
        .order_by(orm.Task.kind, orm.Task.state)
    )


def documents_matched(home: str, patterns: Iterable[str]) -> Select[str]:
    return select(orm.SourceMatch.document).where(
        orm.SourceMatch.home == home, orm.SourceMatch.pattern.in_(list(patterns))
    )


def insert_match(home: str, pattern: str, document: str) -> Insert:
    """Inserts nothing if the pattern of the home found the document before."""
    return insert(orm.SourceMatch).values(home=home, pattern=pattern, document=document).on_conflict_do_nothing()


class LedgerTransaction:
    """
    The operations of the ledger on a connection that the caller holds inside one immediate write transaction. The
    caller commits or rolls back. A stage-changing method takes the task as the caller read it and raises
    `ValueError` if the task changed since then.
    """

    def __init__(self, connection: Connection, lease: timedelta, max_attempts: int) -> None:
        self.connection = connection
        self.lease = lease
        self.max_attempts = max_attempts

    def plan_extracts(self, planned: Iterable[PlannedUnit]) -> int:
        """
        Returns the count of new and reopened tasks. A unit that already has an extract task gets no second one,
        and a superseded one is pending again.
        """
        return sum(self.connection.execute(insert_extract(item)).rowcount for item in planned)

    def plan_reviews(self, passages: Iterable[CitedLines]) -> ReviewsPlanned:
        """
        Plans one review task on the extract unit that holds each passage. A unit gets one review only, so the
        claims that its verifier adds stay unverified.
        """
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
        """The units that extract tasks cover in one revision of a document."""
        return tuple(
            SourceUnit(document=document, revision=revision, first_line=first_line, lines=tuple(lines))
            for document, revision, first_line, lines in self.connection.execute(extract_units_of(document, revision))
        )

    def claim_next(self, kind: TaskKind, worker: Agent, now: datetime) -> ClaimedTask | None:
        """
        The oldest pending task of the kind, or a held task whose lease ended. A judging task that is claimed again
        starts its review again, since the new verifier must read the source before it sees a claim. A worker
        never gets the review of a unit that the same agent on the same model extracted.
        """
        found = self.connection.execute(claimable_task(kind, worker, now - self.lease)).scalar_one_or_none()
        if found is None:
            return None
        task_id = TaskId(found)
        lease = LeaseId(self.connection.execute(insert_lease(task_id)).scalar_one())
        self.connection.execute(lease_task(task_id, lease, worker, now))
        match self.task(task_id):
            case ClaimedTask() as claimed:
                return claimed
            case PendingTask() | JudgingTask() | DoneTask() | FailedTask() | SupersededTask() as other:
                raise ValueError(f"task {other.id} was claimed but reads as {type(other).__name__}")
            case _ as unreachable:
                assert_never(unreachable)

    def task(self, task_id: TaskId) -> Task:
        """Raises `KeyError` for an id that the ledger does not hold."""
        row = self.connection.execute(task_with_id(task_id)).one_or_none()
        if row is None:
            raise KeyError(f"no task {task_id}")
        return stored_task(TaskRow.model_validate(row))

    def task_of_lease(self, lease: LeaseId) -> Task | EndedLease:
        """The task as it is now, while the lease is its latest one. Raises `KeyError` for an unknown lease."""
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
        """Records a refused submission. The refusal that uses the last attempt fails the task."""
        attempts = task.attempts + 1
        state = TaskState.failed if attempts >= self.max_attempts else held_state(task)
        self.change(task, unchanged(task).values(state=state, attempts=attempts, problems=list(problems)))
        match self.task(task.id):
            case ClaimedTask() | JudgingTask() | FailedTask() as refused:
                return refused
            case PendingTask() | DoneTask() | SupersededTask() as other:
                raise ValueError(f"task {other.id} was refused but reads as {type(other).__name__}")
            case _ as unreachable:
                assert_never(unreachable)

    def start_judging(self, task: ClaimedTask, to_judge: tuple[ClaimId, ...], now: datetime) -> JudgingTask:
        """The lease starts again, because the verifier now has a second piece of work."""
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
        """The task keeps its worker, so that the agent that extracted a unit never reviews it."""
        self.change(task, unchanged(task).values(state=TaskState.done, to_judge=None))

    def supersede(self, document: str, revision: str) -> int:
        """
        The document was seen at `revision`. Each pending, claimed or judging task of another revision of it ends
        without a result, since its unit no longer shows the document. Returns the count of ended tasks.
        """
        return self.connection.execute(supersede_other_revisions(document, revision)).rowcount

    def earlier_matches(self, home: str, found: Mapping[str, Iterable[str]]) -> frozenset[str]:
        """
        `found` holds, for each pattern of an `atlas_add_sources` call, the documents of the home that it finds
        now. Returns the documents that earlier calls on the home found with one of these patterns, and records
        the new matches. So a call covers only documents that its own patterns found, and a call with another
        pattern never counts a document as gone.
        """
        earlier = frozenset(self.connection.execute(documents_matched(home, found)).scalars())
        for pattern, documents in found.items():
            for document in documents:
                self.connection.execute(insert_match(home, pattern, document))
        return earlier

    def progress(self) -> Progress:
        counts = tuple(
            TaskCount(TaskKind(kind), TaskState(state), count)
            for kind, state, count in self.connection.execute(task_counts())
        )
        failed: list[FailedTask] = []
        for row in self.connection.execute(failed_tasks()):
            match stored_task(TaskRow.model_validate(row)):
                case FailedTask() as failed_task:
                    failed.append(failed_task)
                case PendingTask() | ClaimedTask() | JudgingTask() | DoneTask() | SupersededTask() as other:
                    raise ValueError(f"task {other.id} is listed as failed but reads as {type(other).__name__}")
                case _ as unreachable:
                    assert_never(unreachable)
        return Progress(counts, tuple(failed))

    def change(self, task: ClaimedTask | JudgingTask, statement: Update) -> None:
        """Runs an update of the task built on `unchanged`, and raises if it matched no row."""
        if self.connection.execute(statement).rowcount != 1:
            raise ValueError(f"task {task.id} changed since it was read")


@dataclass(frozen=True)
class Ledger:
    """
    `lease` is how long a worker holds a task before another worker can claim it. `max_attempts` is the count of
    refused submissions after which a task fails.
    """

    lease: timedelta
    max_attempts: int

    def transaction(self, connection: Connection) -> LedgerTransaction:
        """
        `connection` must be inside a transaction of `AtlasDatabase.writer`, which is immediate: it waits until no
        other process writes the atlas. Writes to the record files and to the index that go with a task change
        belong inside the same transaction, so that writers of one atlas run one after another and a failed write
        leaves the task as it was.
        """
        return LedgerTransaction(connection, self.lease, self.max_attempts)
