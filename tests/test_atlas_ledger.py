import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Agent, Passage, Reading, Script
from agent_skills_mcp.atlas.index import add_documents, add_readings
from agent_skills_mcp.atlas.ledger import (
    ClaimedTask,
    DoneTask,
    EndedLease,
    FailedTask,
    JudgingTask,
    Ledger,
    LedgerTransaction,
    PendingTask,
    PlannedUnit,
    ReviewsPlanned,
    TaskCount,
    TaskId,
    TaskKind,
    TaskState,
)
from agent_skills_mcp.atlas.projects import add_project
from agent_skills_mcp.atlas.units import SourceUnit, document_revision
from agent_skills_mcp.settings import AtlasSettings
from tests.atlas_db import Atlases, Engines, build_test_project
from tests.atlas_units import code_text, read_by_extractor, split_into_units


def start() -> datetime:
    return datetime(2026, 12, 1, 9, 0, 0, 123456, tzinfo=UTC)


def extractor() -> Agent:
    return Agent(kind="agent", name="extractor", model="small")


def verifier() -> Agent:
    return Agent(kind="agent", name="verifier", model="top")


def ledger() -> Ledger:
    return Ledger(AtlasSettings(lease=timedelta(minutes=10), max_attempts=3))


@pytest.fixture
def database(tmp_path: Path) -> Generator[Engines]:
    """Holds the script and its changed revision."""
    with Atlases() as databases:
        opened = databases.open(tmp_path)
        with opened.writer.begin() as connection:
            add_documents(
                connection,
                [
                    code_text(script_document(), load_script(), "codebase:dw"),
                    code_text(script_document(), load_script().replace("insert", "merge"), "codebase:dw"),
                ],
            )
        yield opened


@contextmanager
def transaction(database: Engines) -> Generator[LedgerTransaction]:
    """One immediate write transaction, as the service holds it. It commits when the block ends."""
    with database.writer.begin() as connection:
        yield ledger().transaction(connection)


def load_script() -> str:
    return (
        "insert into sales.customers (customer_key, region)\n"
        "select customer_id,\n"
        "       substr(postal_code, 1, 2)\n"
        "from crm.public.customer\n"
        "where deleted_at is null\n"
        "\n"
        "delete from sales.customers\n"
        "where region is null\n"
    )


def script_document() -> str:
    return "codebase:dw/jobs/load_customers.sql"


def script_units() -> tuple[SourceUnit, ...]:
    return split_into_units(script_document(), load_script(), max_lines=7)


def planned(units: tuple[SourceUnit, ...]) -> list[PlannedUnit]:
    return [PlannedUnit(unit.window, "jobs", position) for position, unit in enumerate(units, start=1)]


def claimed_extract(database: Engines) -> ClaimedTask:
    with transaction(database) as tasks:
        tasks.plan_extracts(planned(script_units()))
        claimed = tasks.claim_next(TaskKind.extract, "jobs", extractor(), start())
    if claimed is None:
        pytest.fail("no extract task to claim")
    return claimed


def claimed_review(database: Engines) -> ClaimedTask:
    unit = claimed_extract(database).unit
    with transaction(database) as tasks:
        tasks.plan_reviews(
            [
                Passage(
                    kind="passage",
                    document=unit.document,
                    revision=unit.revision,
                    first_line=3,
                    last_line=3,
                    quote="substr(postal_code, 1, 2)",
                )
            ]
        )
        claimed = tasks.claim_next(TaskKind.review, "jobs", verifier(), start())
    if claimed is None:
        pytest.fail("no review task to claim")
    return claimed


def test_revision_follows_content() -> None:
    """
    Arrange: the script and the script with one changed line.
    Act: take the revision of each.
    Assert: the revisions differ.
    """
    changed = load_script().replace("deleted_at", "removed_at")

    revisions = {document_revision(text) for text in (load_script(), changed)}

    assert len(revisions) == 2


def test_planning_is_idempotent(database: Engines) -> None:
    """
    Arrange: an empty ledger.
    Act: plan the script's units twice.
    Assert: the second planning adds nothing.
    """
    with transaction(database) as tasks:
        first = tasks.plan_extracts(planned(script_units()))
    with transaction(database) as tasks:
        second = tasks.plan_extracts(planned(script_units()))
        progress = tasks.progress()

    assert (first, second) == (2, 0)
    assert progress.counts == (TaskCount(TaskKind.extract, TaskState.pending, 2),)


def test_claim_gives_stored_unit(database: Engines) -> None:
    """
    Arrange: planned units.
    Act: claim an extract task.
    Assert: the task holds the first unit, what its document is about, and the worker.
    """

    claimed = claimed_extract(database)

    assert (claimed.unit, claimed.about) == (script_units()[0], "codebase:dw")
    assert (claimed.worker, claimed.leased, claimed.attempts) == (extractor(), start(), 0)


def test_lease_expiry(database: Engines) -> None:
    """
    Arrange: a ledger with one task, claimed by one worker.
    Act: claim again before and after the lease ends.
    Assert: the task is claimable again only after the lease ends, under a new lease.
    """
    with transaction(database) as tasks:
        tasks.plan_extracts(planned(script_units()[:1]))
        first = tasks.claim_next(TaskKind.extract, "jobs", extractor(), start())

    with transaction(database) as tasks:
        early = tasks.claim_next(TaskKind.extract, "jobs", verifier(), start() + timedelta(minutes=9))
        late = tasks.claim_next(TaskKind.extract, "jobs", verifier(), start() + timedelta(minutes=10))

    assert first is not None
    assert early is None
    assert late is not None
    assert (late.id, late.worker) == (first.id, verifier())
    assert late.lease != first.lease


def test_attempt_limit(database: Engines) -> None:
    """
    Arrange: a claimed extract task in a ledger that allows three attempts.
    Act: refuse three submissions.
    Assert: the task stays claimed after two refusals and fails with the last problems after the third.
    """
    claimed = claimed_extract(database)

    with transaction(database) as tasks:
        second = tasks.refuse(claimed, ("findings.0: the quote is not in lines 3-3",))
        match second:
            case ClaimedTask():
                third = tasks.refuse(second, ("findings.0: the quote is not in lines 3-3",))
            case JudgingTask() | FailedTask():
                pytest.fail(f"expected a claimed task, got {second}")
        match third:
            case ClaimedTask():
                failed = tasks.refuse(third, ("dataset:dw/sales/orders is not declared",))
            case JudgingTask() | FailedTask():
                pytest.fail(f"expected a claimed task, got {third}")
        progress = tasks.progress()

    assert failed == FailedTask(
        claimed.id, TaskKind.extract, claimed.unit, ("dataset:dw/sales/orders is not declared",), retryable=True
    )
    assert progress.failed == (failed,)


def test_stale_task_is_not_changed(database: Engines) -> None:
    """
    Arrange: a claimed task that a second worker claimed after the lease ended.
    Act: complete the task as the first worker read it.
    Assert: the ledger refuses the change.
    """
    claimed = claimed_extract(database)
    with transaction(database) as tasks:
        tasks.claim_next(TaskKind.extract, "jobs", verifier(), start() + timedelta(hours=1))

    with pytest.raises(ValueError, match="changed since it was read"), transaction(database) as tasks:
        tasks.complete(claimed)


def test_review_reaches_judging_then_done(database: Engines) -> None:
    """
    Arrange: an extract unit with a cited passage, planned for review twice.
    Act: claim the review, move it to judging, then complete it.
    Assert: one review task exists on the extract unit, it lists the claims to judge, and it ends done.
    """
    review = claimed_review(database)
    to_judge = (ClaimId("c-0123456789abcdef"),)

    with transaction(database) as tasks:
        again = tasks.plan_reviews([])
        judging = tasks.start_judging(review, to_judge, start() + timedelta(minutes=5))
        stored = tasks.task(review.id)
        tasks.complete(judging)
        done = tasks.task(review.id)

    assert again == ReviewsPlanned(new_tasks=0, unknown_units=0)
    assert review.unit == script_units()[0]
    assert stored == judging
    assert judging.to_judge == to_judge
    assert done == DoneTask(review.id, TaskKind.review, review.unit)


def test_reviews_count_passages_without_unit(database: Engines) -> None:
    """
    Arrange: an empty ledger.
    Act: plan a review for a passage of a document the ledger does not hold.
    Assert: no task is planned and the passage is counted.
    """
    passage = Passage(kind="passage", document="dw/other.sql", revision="0", first_line=1, last_line=1, quote="x")

    with transaction(database) as tasks:
        planned = tasks.plan_reviews([passage])

    assert planned == ReviewsPlanned(new_tasks=0, unknown_units=1)


def test_extract_task_cannot_judge(database: Engines) -> None:
    """
    Arrange: a claimed extract task.
    Act: move it to judging.
    Assert: the ledger refuses.
    """
    claimed = claimed_extract(database)

    with pytest.raises(ValueError, match="only a review task"), transaction(database) as tasks:
        tasks.start_judging(claimed, (ClaimId("c-0123456789abcdef"),), start())


def test_failed_block_rolls_back(database: Engines) -> None:
    """
    Arrange: a claimed task.
    Act: complete it in a transaction whose block then raises, as a failed file append would.
    Assert: the task is still claimed.
    """
    claimed = claimed_extract(database)

    with pytest.raises(OSError, match="disk full"), transaction(database) as tasks:
        tasks.complete(claimed)
        raise OSError("disk full")
    with transaction(database) as tasks:
        stored = tasks.task(claimed.id)

    assert stored == claimed


def test_unknown_task(database: Engines) -> None:
    """
    Arrange: an empty ledger.
    Act: read a task id it does not hold.
    Assert: the ledger raises KeyError.
    """

    with pytest.raises(KeyError), transaction(database) as tasks:
        tasks.task(TaskId(7))


def test_two_connections_claim_different_tasks(database: Engines, tmp_path: Path) -> None:
    """
    Arrange: one pending task, and two registries on the same atlas directory, as two server processes have.
    Act: claim from both at the same time in two threads.
    Assert: exactly one worker gets the task.
    """
    with transaction(database) as tasks:
        tasks.plan_extracts(planned(script_units()[:1]))
    barrier = threading.Barrier(2)
    results: list[ClaimedTask | None] = []
    lock = threading.Lock()

    def claim(worker: Agent) -> None:
        with Atlases() as databases:
            own = databases.open(tmp_path)
            barrier.wait()
            with transaction(own) as tasks:
                claimed = tasks.claim_next(TaskKind.extract, "jobs", worker, start())
        with lock:
            results.append(claimed)

    threads = [threading.Thread(target=claim, args=(worker,)) for worker in (extractor(), verifier())]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(result is None for result in results) == [False, True]


def test_unclaimed_task_reads_as_pending(database: Engines) -> None:
    """
    Arrange: two planned units, the first one claimed.
    Act: read the task after the claimed one.
    Assert: it is pending with the second unit.
    """
    claimed = claimed_extract(database)

    with transaction(database) as tasks:
        pending = tasks.task(TaskId(claimed.id + 1))

    assert pending == PendingTask(TaskId(claimed.id + 1), TaskKind.extract, script_units()[1])


def test_ended_lease_is_reported(database: Engines) -> None:
    """
    Arrange: a task that a second worker claimed after the lease of the first worker ended.
    Act: read the task under each lease.
    Assert: the first lease reads as ended, and the second reads as the task that the second worker holds.
    """
    first = claimed_extract(database)
    with transaction(database) as tasks:
        second = tasks.claim_next(TaskKind.extract, "jobs", verifier(), start() + timedelta(hours=1))
        ended = tasks.task_of_lease(first.lease)
        if second is None:
            pytest.fail("the task was not claimed again")
        current = tasks.task_of_lease(second.lease)

    assert ended == EndedLease(first.lease, first.id)
    assert current == second


def test_extractor_does_not_get_the_review_of_its_unit(database: Engines) -> None:
    """
    Arrange: a unit that the extractor extracted, planned for review.
    Act: claim the review as the extractor, then as the same agent on another model.
    Assert: the extractor gets no task, and the same name on another model gets the review.
    """
    extract = claimed_extract(database)
    other_model = Agent(kind="agent", name=extractor().name, model="top")
    with transaction(database) as tasks:
        tasks.complete(extract)
        tasks.plan_reviews(
            [
                Passage(
                    kind="passage",
                    document=extract.unit.document,
                    revision=extract.unit.revision,
                    first_line=1,
                    last_line=1,
                    quote="insert into sales.customers",
                )
            ]
        )
        refused = tasks.claim_next(TaskKind.review, "jobs", extractor(), start())
        review = tasks.claim_next(TaskKind.review, "jobs", other_model, start())

    assert refused is None
    assert review is not None
    assert (review.kind, review.unit, review.worker) == (TaskKind.review, extract.unit, other_model)


def test_earlier_matches_follow_the_pattern(database: Engines) -> None:
    """
    Arrange: a ledger that recorded one document found by *.sql and one found by *.md.
    Act: ask for the earlier matches of *.sql, then of a pattern that no call used.
    Assert: only the document of *.sql is returned, and the unknown pattern returns none.
    """
    with transaction(database) as tasks:
        tasks.earlier_matches("codebase:dw", {"*.sql": ["codebase:dw/load.sql"], "*.md": ["codebase:dw/notes.md"]})

    with transaction(database) as tasks:
        by_sql = tasks.earlier_matches("codebase:dw", {"*.sql": []})
        by_other = tasks.earlier_matches("codebase:dw", {"**/*": []})

    assert by_sql == {"codebase:dw/load.sql"}
    assert by_other == frozenset()


def test_extract_units_of_one_revision(database: Engines) -> None:
    """
    Arrange: the units of the script planned at one revision, and the units of a changed script.
    Act: read the extract units of the first revision.
    Assert: they are the units of the first revision, in the order of their lines.
    """
    changed = split_into_units(script_units()[0].document, load_script().replace("insert", "merge"), max_lines=7)
    with transaction(database) as tasks:
        tasks.plan_extracts(planned((*reversed(script_units()), *changed)))
        units = tasks.extract_units(script_units()[0].document, script_units()[0].revision)

    assert units == script_units()


def test_claim_follows_batch_order(database: Engines) -> None:
    """
    Arrange: the script's two units in one batch, the second unit first.
    Act: claim from another batch, then from the batch.
    Assert: the other batch has no task, and the batch gives its first position.
    """
    first, second = script_units()
    with transaction(database) as tasks:
        tasks.plan_extracts([PlannedUnit(second.window, "jobs", 1), PlannedUnit(first.window, "jobs", 2)])
        other = tasks.claim_next(TaskKind.extract, "views", extractor(), start())
        claimed = tasks.claim_next(TaskKind.extract, "jobs", extractor(), start())

    assert other is None
    assert claimed is not None
    assert claimed.unit == second


def failed_by_refusals(tasks: LedgerTransaction, task: ClaimedTask) -> FailedTask:
    """Refuse until the attempts run out."""
    match tasks.refuse(task, ("findings.0: the quote is not in lines 3-3",)):
        case ClaimedTask() as again:
            return failed_by_refusals(tasks, again)
        case FailedTask() as failed:
            return failed
        case JudgingTask() as other:
            pytest.fail(f"expected a claimed or failed task, got {other}")


def test_failed_extract_is_retried_once_by_another_agent(database: Engines) -> None:
    """
    Arrange: an extract task that the extractor failed.
    Act: claim it as the extractor, then as the verifier; fail it again and claim it as a third agent.
    Assert: only the verifier gets it, with fresh attempts; after the second failure nobody gets it, and progress
    lists its batch for a retry only before.
    """
    claimed = claimed_extract(database)
    third = Agent(kind="agent", name="other", model="top")
    with transaction(database) as tasks:
        failed = failed_by_refusals(tasks, claimed)
        progress = tasks.progress()
        same = tasks.claim_next(TaskKind.extract, "jobs", extractor(), start())
        retried = tasks.claim_next(TaskKind.extract, "jobs", verifier(), start())
    if retried is None:
        pytest.fail("the verifier got no retry")
    with transaction(database) as tasks:
        failed_again = failed_by_refusals(tasks, retried)
        none_left = tasks.claim_next(TaskKind.extract, "jobs", third, start())
        final = tasks.progress()

    assert failed.retryable
    assert [(batch.batch, batch.open) for batch in progress.retry_batches] == [("jobs", 1)]
    assert same is not None
    assert same.id != claimed.id
    assert (retried.id, retried.worker, retried.attempts) == (claimed.id, verifier(), 0)
    assert not failed_again.retryable
    assert none_left is None or none_left.id != claimed.id
    assert final.retry_batches == ()
    assert final.failed == (failed_again,)


def test_failed_review_is_not_retried(database: Engines) -> None:
    """
    Arrange: a review task that the verifier failed.
    Act: claim reviews as another agent.
    Assert: the failed review is not retryable and nobody gets it.
    """
    review = claimed_review(database)
    other = Agent(kind="agent", name="other", model="top")
    with transaction(database) as tasks:
        failed = failed_by_refusals(tasks, review)
        again = tasks.claim_next(TaskKind.review, "jobs", other, start())

    assert not failed.retryable
    assert again is None


def test_each_refusal_is_kept(database: Engines) -> None:
    """
    Arrange: an extract task that the extractor failed, then the verifier failed on its retry.
    Act: read the task's refusals.
    Assert: one record per refused submission, oldest first, with its worker, attempt and problems.
    """
    claimed = claimed_extract(database)
    with transaction(database) as tasks:
        failed_by_refusals(tasks, claimed)
        retried = tasks.claim_next(TaskKind.extract, "jobs", verifier(), start())
    if retried is None:
        pytest.fail("the verifier got no retry")
    with transaction(database) as tasks:
        failed_by_refusals(tasks, retried)
        refusals = tasks.refusals(claimed.id)

    assert [(refusal.worker, refusal.attempt) for refusal in refusals] == [
        (extractor(), 1),
        (extractor(), 2),
        (extractor(), 3),
        (verifier(), 1),
        (verifier(), 2),
        (verifier(), 3),
    ]
    assert {refusal.problems for refusal in refusals} == {("findings.0: the quote is not in lines 3-3",)}
    assert [refusal.lease for refusal in refusals[3:]] == [retried.lease] * 3


def claimed_latest_extract(database: Engines) -> ClaimedTask:
    """Read the script's two revisions, the changed one last, and claim an extract task on the changed one."""
    changed = load_script().replace("insert", "merge")
    readings = [
        Reading(
            readers=read_by_extractor(),
            document=script_document(),
            revision=document_revision(text),
            producer=Script(kind="script", name="add-sources"),
            recorded=start() + timedelta(hours=hour),
        )
        for hour, text in enumerate((load_script(), changed))
    ]
    with database.writer.begin() as connection:
        add_project(connection, build_test_project(), start())
        add_readings(connection, build_test_project().id, readings)
    units = split_into_units(script_document(), changed, max_lines=7)
    with transaction(database) as tasks:
        tasks.plan_extracts(planned(units))
        claimed = tasks.claim_next(TaskKind.extract, "jobs", extractor(), start())
    if claimed is None:
        pytest.fail("no extract task to claim")
    return claimed


@pytest.mark.parametrize("selection", ["every", "chosen"])
def test_requeue_reopens_failed_tasks_and_keeps_the_rest(database: Engines, selection: str) -> None:
    """
    Arrange: one extract task failed for good after its retry, and one done.
    Act: requeue the failed tasks below the codebase's folder, every one or the failed task by its id.
    Assert: only the failed task waits again, with fresh attempts and its retry; the extractor can claim it, the
    done task stays done, and its refusals stay.
    """
    claimed = claimed_latest_extract(database)
    with transaction(database) as tasks:
        failed_by_refusals(tasks, claimed)
        retried = tasks.claim_next(TaskKind.extract, "jobs", verifier(), start())
    if retried is None:
        pytest.fail("the verifier got no retry")
    with transaction(database) as tasks:
        failed_by_refusals(tasks, retried)
        done = tasks.claim_next(TaskKind.extract, "jobs", extractor(), start())
        if done is None:
            pytest.fail("no second extract task")
        tasks.complete(done)
    with transaction(database) as tasks:
        match selection:
            case "chosen":
                count = tasks.requeue_failed(["codebase:dw"], [claimed.id])
            case _:
                count = tasks.requeue_failed(["codebase:dw"])
        requeued = tasks.task(claimed.id)
        still_done = tasks.task(done.id)
        progress = tasks.progress()
        again = tasks.claim_next(TaskKind.extract, "jobs", extractor(), start())
        refusals = tasks.refusals(claimed.id)

    assert count == 1
    assert requeued == PendingTask(claimed.id, TaskKind.extract, claimed.unit)
    assert still_done == DoneTask(done.id, TaskKind.extract, done.unit)
    assert progress.failed == ()
    assert again is not None
    assert (again.id, again.attempts) == (claimed.id, 0)
    assert len(refusals) == 6


def test_requeue_skips_other_folders_ids_and_revisions(database: Engines) -> None:
    """
    Arrange: a failed extract task on the latest revision, and one on an older revision.
    Act: requeue below another folder, then below its folder with an id that is not its own, then every one.
    Assert: the first two requeue nothing; the last requeues only the task on the latest revision.
    """
    old = claimed_extract(database)
    latest = claimed_latest_extract(database)
    with transaction(database) as tasks:
        failed_by_refusals(tasks, old)
        failed_by_refusals(tasks, latest)
        elsewhere = tasks.requeue_failed(["codebase:other"])
        other_id = tasks.requeue_failed(["codebase:dw"], [TaskId(latest.id + 100)])
        every = tasks.requeue_failed(["codebase:dw"])
        kept = tasks.task(old.id)

    assert (elsewhere, other_id, every) == (0, 0, 1)
    assert isinstance(kept, FailedTask)
