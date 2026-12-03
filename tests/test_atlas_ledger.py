import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Agent, Passage
from agent_skills_mcp.atlas.db import AtlasDatabase
from agent_skills_mcp.atlas.index import add_documents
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
from agent_skills_mcp.atlas.units import SourceUnit, split_into_units
from agent_skills_mcp.settings import AtlasSettings
from tests.atlas_db import Atlases


def start() -> datetime:
    return datetime(2026, 12, 1, 9, 0, 0, 123456, tzinfo=UTC)


def extractor() -> Agent:
    return Agent(kind="agent", name="extractor", model="small")


def verifier() -> Agent:
    return Agent(kind="agent", name="verifier", model="top")


def ledger() -> Ledger:
    return Ledger(AtlasSettings(lease=timedelta(minutes=10), max_attempts=3))


@pytest.fixture
def database(tmp_path: Path) -> Generator[AtlasDatabase]:
    """Holds the script and its changed revision."""
    with Atlases() as databases:
        opened = databases.open(tmp_path)
        with opened.writer.begin() as connection:
            add_documents(connection, {script_document(): load_script()})
            add_documents(connection, {script_document(): load_script().replace("insert", "merge")})
        yield opened


@contextmanager
def transaction(database: AtlasDatabase) -> Generator[LedgerTransaction]:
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
    return [PlannedUnit(unit, "codebase:dw") for unit in units]


def claimed_extract(database: AtlasDatabase) -> ClaimedTask:
    with transaction(database) as tasks:
        tasks.plan_extracts(planned(script_units()))
        claimed = tasks.claim_next(TaskKind.extract, extractor(), start())
    if claimed is None:
        pytest.fail("no extract task to claim")
    return claimed


def claimed_review(database: AtlasDatabase) -> ClaimedTask:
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
        split_into_units("codebase:dw/jobs/load_customers.sql", text, max_lines=7)[0].revision
        for text in (load_script(), changed)
    }

    assert len(revisions) == 2


def test_planning_is_idempotent(database: AtlasDatabase) -> None:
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


def test_claim_gives_stored_unit(database: AtlasDatabase) -> None:
    """
    Arrange: planned units.
    Act: claim an extract task.
    Assert: the task holds the first unit, what its document is about, and the worker.
    """

    claimed = claimed_extract(database)

    assert (claimed.unit, claimed.about) == (script_units()[0], "codebase:dw")
    assert (claimed.worker, claimed.leased, claimed.attempts) == (extractor(), start(), 0)


def test_lease_expiry(database: AtlasDatabase) -> None:
    """
    Arrange: a ledger with one task, claimed by one worker.
    Act: claim again before and after the lease ends.
    Assert: the task is claimable again only after the lease ends, under a new lease.
    """
    with transaction(database) as tasks:
        tasks.plan_extracts(planned(script_units()[:1]))
        first = tasks.claim_next(TaskKind.extract, extractor(), start())

    with transaction(database) as tasks:
        early = tasks.claim_next(TaskKind.extract, verifier(), start() + timedelta(minutes=9))
        late = tasks.claim_next(TaskKind.extract, verifier(), start() + timedelta(minutes=10))

    assert first is not None
    assert early is None
    assert late is not None
    assert (late.id, late.worker) == (first.id, verifier())
    assert late.lease != first.lease


def test_attempt_limit(database: AtlasDatabase) -> None:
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
        claimed.id, TaskKind.extract, claimed.unit, ("dataset:dw/sales/orders is not declared",)
    )
    assert progress.failed == (failed,)


def test_stale_task_is_not_changed(database: AtlasDatabase) -> None:
    """
    Arrange: a claimed task that a second worker claimed after the lease ended.
    Act: complete the task as the first worker read it.
    Assert: the ledger refuses the change.
    """
    claimed = claimed_extract(database)
    with transaction(database) as tasks:
        tasks.claim_next(TaskKind.extract, verifier(), start() + timedelta(hours=1))

    with pytest.raises(ValueError, match="changed since it was read"), transaction(database) as tasks:
        tasks.complete(claimed)


def test_review_reaches_judging_then_done(database: AtlasDatabase) -> None:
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


def test_reviews_count_passages_without_unit(database: AtlasDatabase) -> None:
    """
    Arrange: an empty ledger.
    Act: plan a review for a passage of a document the ledger does not hold.
    Assert: no task is planned and the passage is counted.
    """
    passage = Passage(kind="passage", document="dw/other.sql", revision="0", first_line=1, last_line=1, quote="x")

    with transaction(database) as tasks:
        planned = tasks.plan_reviews([passage])

    assert planned == ReviewsPlanned(new_tasks=0, unknown_units=1)


def test_extract_task_cannot_judge(database: AtlasDatabase) -> None:
    """
    Arrange: a claimed extract task.
    Act: move it to judging.
    Assert: the ledger refuses.
    """
    claimed = claimed_extract(database)

    with pytest.raises(ValueError, match="only a review task"), transaction(database) as tasks:
        tasks.start_judging(claimed, (ClaimId("c-0123456789abcdef"),), start())


def test_failed_block_rolls_back(database: AtlasDatabase) -> None:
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


def test_unknown_task(database: AtlasDatabase) -> None:
    """
    Arrange: an empty ledger.
    Act: read a task id it does not hold.
    Assert: the ledger raises KeyError.
    """

    with pytest.raises(KeyError), transaction(database) as tasks:
        tasks.task(TaskId(7))


def test_two_connections_claim_different_tasks(database: AtlasDatabase, tmp_path: Path) -> None:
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
                claimed = tasks.claim_next(TaskKind.extract, worker, start())
        with lock:
            results.append(claimed)

    threads = [threading.Thread(target=claim, args=(worker,)) for worker in (extractor(), verifier())]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(result is None for result in results) == [False, True]


def test_unclaimed_task_reads_as_pending(database: AtlasDatabase) -> None:
    """
    Arrange: two planned units, the first one claimed.
    Act: read the task after the claimed one.
    Assert: it is pending with the second unit.
    """
    claimed = claimed_extract(database)

    with transaction(database) as tasks:
        pending = tasks.task(TaskId(claimed.id + 1))

    assert pending == PendingTask(TaskId(claimed.id + 1), TaskKind.extract, script_units()[1])


def test_ended_lease_is_reported(database: AtlasDatabase) -> None:
    """
    Arrange: a task that a second worker claimed after the lease of the first worker ended.
    Act: read the task under each lease.
    Assert: the first lease reads as ended, and the second reads as the task that the second worker holds.
    """
    first = claimed_extract(database)
    with transaction(database) as tasks:
        second = tasks.claim_next(TaskKind.extract, verifier(), start() + timedelta(hours=1))
        ended = tasks.task_of_lease(first.lease)
        if second is None:
            pytest.fail("the task was not claimed again")
        current = tasks.task_of_lease(second.lease)

    assert ended == EndedLease(first.lease, first.id)
    assert current == second


def test_extractor_does_not_get_the_review_of_its_unit(database: AtlasDatabase) -> None:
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
        refused = tasks.claim_next(TaskKind.review, extractor(), start())
        review = tasks.claim_next(TaskKind.review, other_model, start())

    assert refused is None
    assert review is not None
    assert (review.kind, review.unit, review.worker) == (TaskKind.review, extract.unit, other_model)


def test_earlier_matches_follow_the_pattern(database: AtlasDatabase) -> None:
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


def test_extract_units_of_one_revision(database: AtlasDatabase) -> None:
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
