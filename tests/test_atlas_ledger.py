import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Agent, Passage
from agent_skills_mcp.atlas.ledger import (
    ClaimedTask,
    DoneTask,
    FailedTask,
    JudgingTask,
    Ledger,
    PendingTask,
    ReviewsPlanned,
    TaskCount,
    TaskId,
    TaskKind,
    TaskState,
)
from agent_skills_mcp.atlas.submission import SourceUnit
from agent_skills_mcp.atlas.units import split_into_units


def start() -> datetime:
    return datetime(2026, 12, 1, 9, 0, 0, 123456, tzinfo=UTC)


def extractor() -> Agent:
    return Agent(kind="agent", name="extractor", model="small")


def verifier() -> Agent:
    return Agent(kind="agent", name="verifier", model="top")


def open_ledger(atlas_dir: Path) -> Ledger:
    return Ledger(atlas_dir, lease=timedelta(minutes=10), max_attempts=3)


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


def script_units() -> tuple[SourceUnit, ...]:
    return split_into_units("dw/jobs/load_customers.sql", load_script(), max_lines=7)


def claimed_extract(ledger: Ledger) -> ClaimedTask:
    with ledger.transaction() as tasks:
        tasks.plan_extracts(script_units())
        claimed = tasks.claim_next(TaskKind.extract, extractor(), start())
    if claimed is None:
        pytest.fail("no extract task to claim")
    return claimed


def claimed_review(ledger: Ledger) -> ClaimedTask:
    unit = claimed_extract(ledger).unit
    with ledger.transaction() as tasks:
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
        claimed = tasks.claim_next(TaskKind.review, verifier(), start())
    if claimed is None:
        pytest.fail("no review task to claim")
    return claimed


def test_window_ends_at_blank_line() -> None:
    """
    Arrange: a script of eight lines with a blank line at line 6.
    Act: split it into windows of at most seven lines.
    Assert: the first window ends at the blank line and the second keeps the file's line numbers.
    """
    units = script_units()

    assert [(unit.first_line, unit.last_line) for unit in units] == [(1, 6), (7, 8)]
    assert units[1].lines == ("delete from sales.customers", "where region is null")
    assert units[0].revision == units[1].revision


def test_window_without_blank_line_ends_at_limit() -> None:
    """
    Arrange: ten lines with no blank line and a final line feed.
    Act: split them into windows of at most four lines.
    Assert: the windows hold four, four and two lines.
    """
    text = "".join(f"line {number}\n" for number in range(1, 11))

    units = split_into_units("notes/plain.txt", text, max_lines=4)

    assert [(unit.first_line, unit.last_line) for unit in units] == [(1, 4), (5, 8), (9, 10)]
    assert units[2].lines == ("line 9", "line 10")


def test_revision_follows_content() -> None:
    """
    Arrange: the script and the script with one changed line.
    Act: split both.
    Assert: the revisions differ.
    """
    changed = load_script().replace("deleted_at", "removed_at")

    revisions = {
        split_into_units("dw/jobs/load_customers.sql", text, max_lines=7)[0].revision
        for text in (load_script(), changed)
    }

    assert len(revisions) == 2


def test_planning_is_idempotent(tmp_path: Path) -> None:
    """
    Arrange: an empty ledger.
    Act: plan the script's units twice.
    Assert: the second planning adds nothing, and git ignores the work directory.
    """
    ledger = open_ledger(tmp_path)

    with ledger.transaction() as tasks:
        first = tasks.plan_extracts(script_units())
    with ledger.transaction() as tasks:
        second = tasks.plan_extracts(script_units())
        progress = tasks.progress()

    assert (first, second) == (2, 0)
    assert progress.counts == (TaskCount(TaskKind.extract, TaskState.pending, 2),)
    assert (tmp_path / ".work" / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_claim_gives_stored_unit(tmp_path: Path) -> None:
    """
    Arrange: planned units.
    Act: claim an extract task.
    Assert: the task holds the first unit and the worker.
    """
    ledger = open_ledger(tmp_path)

    claimed = claimed_extract(ledger)

    assert claimed.unit == script_units()[0]
    assert (claimed.worker, claimed.leased, claimed.attempts) == (extractor(), start(), 0)


def test_lease_expiry(tmp_path: Path) -> None:
    """
    Arrange: a ledger with one task, claimed by one worker.
    Act: claim again before and after the lease ends.
    Assert: the task is claimable again only after the lease ends.
    """
    ledger = open_ledger(tmp_path)
    with ledger.transaction() as tasks:
        tasks.plan_extracts(script_units()[:1])
        first = tasks.claim_next(TaskKind.extract, extractor(), start())

    with ledger.transaction() as tasks:
        early = tasks.claim_next(TaskKind.extract, verifier(), start() + timedelta(minutes=9))
        late = tasks.claim_next(TaskKind.extract, verifier(), start() + timedelta(minutes=10))

    assert first is not None
    assert early is None
    assert late is not None
    assert (late.id, late.worker) == (first.id, verifier())


def test_attempt_limit(tmp_path: Path) -> None:
    """
    Arrange: a claimed extract task in a ledger that allows three attempts.
    Act: refuse three submissions.
    Assert: the task stays claimed after two refusals and fails with the last problems after the third.
    """
    ledger = open_ledger(tmp_path)
    claimed = claimed_extract(ledger)

    with ledger.transaction() as tasks:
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
        claimed.id, TaskKind.extract, claimed.unit, ("dataset:dw/sales/orders is not declared",)
    )
    assert progress.failed == (failed,)


def test_stale_task_is_not_changed(tmp_path: Path) -> None:
    """
    Arrange: a claimed task that a second worker claimed after the lease ended.
    Act: complete the task as the first worker read it.
    Assert: the ledger refuses the change.
    """
    ledger = open_ledger(tmp_path)
    claimed = claimed_extract(ledger)
    with ledger.transaction() as tasks:
        tasks.claim_next(TaskKind.extract, verifier(), start() + timedelta(hours=1))

    with pytest.raises(ValueError, match="changed since it was read"), ledger.transaction() as tasks:
        tasks.complete(claimed)


def test_review_reaches_judging_then_done(tmp_path: Path) -> None:
    """
    Arrange: an extract unit with a cited passage, planned for review twice.
    Act: claim the review, move it to judging, then complete it.
    Assert: one review task exists on the extract unit, it lists the claims to judge, and it ends done.
    """
    ledger = open_ledger(tmp_path)
    review = claimed_review(ledger)
    to_judge = (ClaimId("c-0123456789abcdef"),)

    with ledger.transaction() as tasks:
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


def test_reviews_count_passages_without_unit(tmp_path: Path) -> None:
    """
    Arrange: an empty ledger.
    Act: plan a review for a passage of a document the ledger does not hold.
    Assert: no task is planned and the passage is counted.
    """
    ledger = open_ledger(tmp_path)
    passage = Passage(kind="passage", document="dw/other.sql", revision="0", first_line=1, last_line=1, quote="x")

    with ledger.transaction() as tasks:
        planned = tasks.plan_reviews([passage])

    assert planned == ReviewsPlanned(new_tasks=0, unknown_units=1)


def test_extract_task_cannot_judge(tmp_path: Path) -> None:
    """
    Arrange: a claimed extract task.
    Act: move it to judging.
    Assert: the ledger refuses.
    """
    ledger = open_ledger(tmp_path)
    claimed = claimed_extract(ledger)

    with pytest.raises(ValueError, match="only a review task"), ledger.transaction() as tasks:
        tasks.start_judging(claimed, (ClaimId("c-0123456789abcdef"),), start())


def test_failed_block_rolls_back(tmp_path: Path) -> None:
    """
    Arrange: a claimed task.
    Act: complete it in a transaction whose block then raises, as a failed file append would.
    Assert: the task is still claimed.
    """
    ledger = open_ledger(tmp_path)
    claimed = claimed_extract(ledger)

    with pytest.raises(OSError, match="disk full"), ledger.transaction() as tasks:
        tasks.complete(claimed)
        raise OSError("disk full")
    with ledger.transaction() as tasks:
        stored = tasks.task(claimed.id)

    assert stored == claimed


def test_unknown_task(tmp_path: Path) -> None:
    """
    Arrange: an empty ledger.
    Act: read a task id it does not hold.
    Assert: the ledger raises KeyError.
    """
    ledger = open_ledger(tmp_path)

    with pytest.raises(KeyError), ledger.transaction() as tasks:
        tasks.task(TaskId(7))


def test_two_connections_claim_different_tasks(tmp_path: Path) -> None:
    """
    Arrange: one pending task and two ledgers on the same atlas directory.
    Act: claim from both at the same time in two threads.
    Assert: exactly one worker gets the task.
    """
    with open_ledger(tmp_path).transaction() as tasks:
        tasks.plan_extracts(script_units()[:1])
    barrier = threading.Barrier(2)
    results: list[ClaimedTask | None] = []
    lock = threading.Lock()

    def claim(worker: Agent) -> None:
        ledger = open_ledger(tmp_path)
        barrier.wait()
        with ledger.transaction() as tasks:
            claimed = tasks.claim_next(TaskKind.extract, worker, start())
        with lock:
            results.append(claimed)

    threads = [threading.Thread(target=claim, args=(worker,)) for worker in (extractor(), verifier())]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(result is None for result in results) == [False, True]


def test_unclaimed_task_reads_as_pending(tmp_path: Path) -> None:
    """
    Arrange: two planned units, the first one claimed.
    Act: read the task after the claimed one.
    Assert: it is pending with the second unit.
    """
    ledger = open_ledger(tmp_path)
    claimed = claimed_extract(ledger)

    with ledger.transaction() as tasks:
        pending = tasks.task(TaskId(claimed.id + 1))

    assert pending == PendingTask(TaskId(claimed.id + 1), TaskKind.extract, script_units()[1])
