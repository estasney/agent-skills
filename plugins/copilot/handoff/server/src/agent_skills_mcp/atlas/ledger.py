"""
The task ledger of one atlas: which units of source wait for an agent, which agent holds them, and how they ended.

The ledger keeps the text of each unit, so a worker and its verifier read the same lines even after the file
changed. It is local state in `.work/ledger.sqlite` and is not committed.
"""

import json
import sqlite3
from collections.abc import Generator, Iterable, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import NewType, Protocol, assert_never

from pydantic import BaseModel, Json

from agent_skills_mcp.atlas.base import ClaimId, ParsedClaimId
from agent_skills_mcp.atlas.claims import Agent
from agent_skills_mcp.atlas.files import work_directory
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


type Task = PendingTask | ClaimedTask | JudgingTask | DoneTask | FailedTask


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
    """One row of the task table. Its field names are the column names."""

    id: int
    kind: TaskKind
    document: str
    revision: str
    first_line: int
    lines: Json[tuple[str, ...]]
    about: str
    state: TaskState
    lease: int | None
    worker_name: str | None
    worker_model: str | None
    leased_at: int | None
    attempts: int
    problems: Json[tuple[str, ...]] | None
    to_judge: Json[tuple[ParsedClaimId, ...]] | None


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


class LedgerTransaction:
    """
    The operations of the ledger inside one immediate transaction. A stage-changing method takes the task as
    the caller read it and raises `ValueError` if the task changed since then.
    """

    def __init__(self, connection: sqlite3.Connection, lease: timedelta, max_attempts: int) -> None:
        self.connection = connection
        self.lease = lease
        self.max_attempts = max_attempts

    def plan_extracts(self, planned: Iterable[PlannedUnit]) -> int:
        """Returns the count of new tasks. A unit that already has an extract task gets no second one."""
        count = 0
        for item in planned:
            unit = item.unit
            cursor = self.connection.execute(
                "insert or ignore into task (kind, document, revision, first_line, last_line, lines, about, state)"
                " values (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    TaskKind.extract,
                    unit.document,
                    unit.revision,
                    unit.first_line,
                    unit.last_line,
                    json.dumps(unit.lines),
                    item.about,
                    TaskState.pending,
                ),
            )
            count += cursor.rowcount
        return count

    def plan_reviews(self, passages: Iterable[CitedLines]) -> ReviewsPlanned:
        """
        Plans one review task on the extract unit that holds each passage. A unit gets one review only, so the
        claims that its verifier adds stay unverified.
        """
        new_tasks = 0
        unknown_units = 0
        for passage in passages:
            found = self.connection.execute(
                "select id from task where kind = ? and document = ? and revision = ?"
                " and first_line <= ? and last_line >= ? order by id limit 1",
                (TaskKind.extract, passage.document, passage.revision, passage.first_line, passage.last_line),
            ).fetchone()
            if found is None:
                unknown_units += 1
                continue
            cursor = self.connection.execute(
                "insert or ignore into task (kind, document, revision, first_line, last_line, lines, about, state)"
                " select ?, document, revision, first_line, last_line, lines, about, ? from task where id = ?",
                (TaskKind.review, TaskState.pending, found[0]),
            )
            new_tasks += cursor.rowcount
        return ReviewsPlanned(new_tasks, unknown_units)

    def claim_next(self, kind: TaskKind, worker: Agent, now: datetime) -> ClaimedTask | None:
        """
        The oldest pending task of the kind, or a held task whose lease ended. A judging task that is claimed again
        starts its review again, since the new verifier must read the source before it sees a claim. A worker
        never gets the review of a unit that the same agent on the same model extracted.
        """
        found = self.connection.execute(
            """
            select id from task
            where kind = :kind and (state = :pending or (state in (:claimed, :judging) and leased_at <= :expired))
                and not (
                    kind = :review and exists (
                        select 1 from task as extract
                        where extract.kind = :extract and extract.document = task.document
                            and extract.revision = task.revision and extract.first_line = task.first_line
                            and extract.last_line = task.last_line
                            and extract.worker_name = :name and extract.worker_model = :model
                    )
                )
            order by id limit 1
            """,
            {
                "kind": kind,
                "pending": TaskState.pending,
                "claimed": TaskState.claimed,
                "judging": TaskState.judging,
                "expired": microseconds(now - self.lease),
                "review": TaskKind.review,
                "extract": TaskKind.extract,
                "name": worker.name,
                "model": worker.model,
            },
        ).fetchone()
        if found is None:
            return None
        lease = self.connection.execute("insert into lease (task) values (?)", (found[0],)).lastrowid
        self.connection.execute(
            "update task set state = ?, lease = ?, worker_name = ?, worker_model = ?, leased_at = ?, to_judge = null"
            " where id = ?",
            (TaskState.claimed, lease, worker.name, worker.model, microseconds(now), found[0]),
        )
        match self.task(TaskId(found[0])):
            case ClaimedTask() as claimed:
                return claimed
            case PendingTask() | JudgingTask() | DoneTask() | FailedTask() as other:
                raise ValueError(f"task {other.id} was claimed but reads as {type(other).__name__}")
            case _ as unreachable:
                assert_never(unreachable)

    def task(self, task_id: TaskId) -> Task:
        """Raises `KeyError` for an id that the ledger does not hold."""
        row = self.connection.execute(
            f"select {', '.join(TaskRow.model_fields)} from task where id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no task {task_id}")
        return stored_task(TaskRow.model_validate(dict(zip(TaskRow.model_fields, row, strict=True))))

    def task_of_lease(self, lease: LeaseId) -> Task | EndedLease:
        """The task as it is now, while the lease is its latest one. Raises `KeyError` for an unknown lease."""
        row = self.connection.execute(
            "select task.id, task.lease from lease join task on task.id = lease.task where lease.id = ?", (lease,)
        ).fetchone()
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
        state = TaskState.failed if attempts >= self.max_attempts else self.state_of(task)
        self.change(task, "state = ?, attempts = ?, problems = ?", (state, attempts, json.dumps(problems)))
        match self.task(task.id):
            case ClaimedTask() | JudgingTask() | FailedTask() as refused:
                return refused
            case PendingTask() | DoneTask() as other:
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
            "state = ?, leased_at = ?, to_judge = ?",
            (TaskState.judging, microseconds(now), json.dumps(to_judge)),
        )
        return JudgingTask(task.id, task.unit, task.lease, task.worker, now, task.attempts, to_judge)

    def complete(self, task: ClaimedTask | JudgingTask) -> None:
        """The task keeps its worker, so that the agent that extracted a unit never reviews it."""
        self.change(task, "state = ?, to_judge = null", (TaskState.done,))

    def earlier_matches(self, home: str, found: Mapping[str, Iterable[str]]) -> frozenset[str]:
        """
        `found` holds, for each pattern of an `atlas_add_sources` call, the documents of the home that it finds
        now. Returns the documents that earlier calls on the home found with one of these patterns, and records
        the new matches. So a call covers only documents that its own patterns found, and a call with another
        pattern never counts a document as gone.
        """
        earlier = frozenset(
            document
            for pattern in found
            for (document,) in self.connection.execute(
                "select document from source_match where home = ? and pattern = ?", (home, pattern)
            )
        )
        self.connection.executemany(
            "insert or ignore into source_match values (?, ?, ?)",
            [(home, pattern, document) for pattern, documents in found.items() for document in documents],
        )
        return earlier

    def progress(self) -> Progress:
        counts = tuple(
            TaskCount(TaskKind(kind), TaskState(state), count)
            for kind, state, count in self.connection.execute(
                "select kind, state, count(*) from task group by kind, state order by kind, state"
            )
        )
        failed = self.connection.execute("select id from task where state = ? order by id", (TaskState.failed,))
        failed_tasks: list[FailedTask] = []
        for (task_id,) in failed.fetchall():
            match self.task(TaskId(task_id)):
                case FailedTask() as failed_task:
                    failed_tasks.append(failed_task)
                case PendingTask() | ClaimedTask() | JudgingTask() | DoneTask() as other:
                    raise ValueError(f"task {other.id} is listed as failed but reads as {type(other).__name__}")
                case _ as unreachable:
                    assert_never(unreachable)
        return Progress(counts, tuple(failed_tasks))

    @staticmethod
    def state_of(task: ClaimedTask | JudgingTask) -> TaskState:
        match task:
            case ClaimedTask():
                return TaskState.claimed
            case JudgingTask():
                return TaskState.judging
            case _:
                assert_never(task)

    def change(self, task: ClaimedTask | JudgingTask, assignments: str, values: tuple[object, ...]) -> None:
        """Updates the task only if its stage, lease, lease time and attempts are still as the caller read them."""
        cursor = self.connection.execute(
            f"update task set {assignments} where id = ? and state = ? and lease = ? and leased_at = ? and attempts = ?",
            (*values, task.id, self.state_of(task), task.lease, microseconds(task.leased), task.attempts),
        )
        if cursor.rowcount != 1:
            raise ValueError(f"task {task.id} changed since it was read")


@dataclass(frozen=True)
class Ledger:
    """
    `lease` is how long a worker holds a task before another worker can claim it. `max_attempts` is the count of
    refused submissions after which a task fails.
    """

    atlas_dir: Path
    lease: timedelta
    max_attempts: int

    @contextmanager
    def transaction(self) -> Generator[LedgerTransaction]:
        """
        One immediate transaction: it waits until no other process writes the ledger. Writes to the atlas files that
        go with a task change belong inside it, so that writers of one atlas run one after another. The transaction
        commits when the block ends and rolls back when the block raises.
        """
        path = work_directory(self.atlas_dir) / "ledger.sqlite"
        with closing(sqlite3.connect(path, timeout=60, isolation_level=None)) as connection:
            connection.execute("pragma journal_mode = wal")
            connection.execute("begin immediate")
            with connection:
                create_tables(connection)
                yield LedgerTransaction(connection, self.lease, self.max_attempts)


def create_tables(connection: sqlite3.Connection) -> None:
    """
    The ledger is local state that no file can restore, so a ledger of another schema version is not changed:
    the error asks for a new one.
    """
    version = 2
    (stored,) = connection.execute("pragma user_version").fetchone()
    if stored == version:
        return
    if connection.execute("select 1 from sqlite_schema").fetchone() is not None:
        raise ValueError(
            f"the task ledger .work/ledger.sqlite has schema version {stored}, not {version}: "
            "delete it, then add the sources and datasets again to plan their tasks"
        )
    connection.execute(
        """
        create table task (
            id integer primary key,
            kind text not null,
            document text not null,
            revision text not null,
            first_line integer not null,
            last_line integer not null,
            lines text not null,
            about text not null,
            state text not null,
            lease integer,
            worker_name text,
            worker_model text,
            leased_at integer,
            attempts integer not null default 0,
            problems text,
            to_judge text,
            unique (document, revision, first_line, last_line, kind)
        )
        """
    )
    connection.execute("create index task_by_kind_state on task (kind, state)")
    connection.execute("create table lease (id integer primary key, task integer not null references task (id))")
    connection.execute(
        """
        create table source_match (
            home text not null,
            pattern text not null,
            document text not null,
            primary key (home, pattern, document)
        )
        """
    )
    connection.execute(f"pragma user_version = {version}")
