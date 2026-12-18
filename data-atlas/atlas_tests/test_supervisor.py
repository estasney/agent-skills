from collections.abc import Sequence

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pytest_mock import MockerFixture

from data_atlas.leases import Counts
from data_atlas.supervisor import ClaudeCode, Remaining, Step, WorkerHandle, launcher, supervise
from data_atlas.work import MostOpen, OpenScope, picker


class FakeLauncher:
    def __init__(self, lives: int) -> None:
        self.lives = lives
        self.started: list[Step] = []
        self.alive: dict[str, int] = {}

    def start(self, step: Step, scope: str | None) -> WorkerHandle:
        handle = WorkerHandle(id=f"{step.value}-{len(self.started)}", step=step, scope=scope)
        self.started.append(step)
        self.alive[handle.id] = self.lives
        return handle

    def running(self) -> Sequence[WorkerHandle]:
        return [
            WorkerHandle(id=name, step=Step(name.split("-")[0]), scope=None)
            for name, left in self.alive.items()
            if left > 0
        ]

    def tick(self) -> None:
        self.alive = {name: left - 1 for name, left in self.alive.items()}


def looked(counts: list[tuple[int, int, int]]) -> list[Remaining]:
    return [
        Remaining(texts=Counts(open=texts), names=Counts(open=names), entities=Counts(open=entities))
        for texts, names, entities in counts
    ]


@pytest.mark.parametrize(
    ("counts", "lives", "expected"),
    [
        ([(2, 0, 0), (1, 1, 0), (0, 0, 1), (0, 0, 0)], 1, [Step.MARK, Step.MARK, Step.LINK, Step.CLASSIFY]),
        ([(1, 1, 1), (1, 1, 1), (0, 0, 0), (0, 0, 0)], 5, [Step.MARK, Step.LINK, Step.CLASSIFY]),
    ],
)
def test_the_supervisor_starts_one_worker_per_step_with_open_work(
    counts: list[tuple[int, int, int]], lives: int, expected: list[Step]
) -> None:
    """
    Arrange: a fake launcher whose workers run for a number of ticks, and a sequence of open counts.
    Act: supervise until it returns.
    Assert: it starts a worker for each step with open work when no worker of that step runs, and returns when no
    work is open or leased and no worker runs.
    """
    fake = FakeLauncher(lives)
    seen = iter([*looked(counts), *looked([(0, 0, 0)] * 10)])

    def wait(_: float) -> None:
        fake.tick()

    supervise(fake, look=lambda: next(seen), wait=wait, now=lambda: 0.0, leased=lambda _, __: True)
    assert fake.started == expected, f"started {fake.started}"
    assert fake.running() == []


class World:
    def __init__(self, items: int, attempts: int, outcomes: list[str]) -> None:
        self.now = 0.0
        self.attempts = attempts
        self.outcomes = outcomes
        self.state: list[str] = ["open"] * items
        self.expiries: list[int] = [0] * items
        self.until: list[float] = [0.0] * items
        self.started = 0
        self.workers: dict[str, tuple[int, str, int | None]] = {}
        self.leases: list[float] = []

    def leased(self, step: Step, since: float) -> bool:
        return any(at >= since for at in self.leases)

    def expire(self) -> None:
        for at, state in enumerate(self.state):
            if state == "leased" and self.until[at] <= self.now:
                self.expiries[at] += 1
                self.state[at] = "failed" if self.expiries[at] >= self.attempts else "open"

    def look(self) -> Remaining:
        self.expire()
        leased = [self.until[at] for at, state in enumerate(self.state) if state == "leased"]
        return Remaining(
            texts=Counts(
                open=self.state.count("open"), leased=self.state.count("leased"), failed=self.state.count("failed")
            ),
            names=Counts(),
            entities=Counts(),
            next_expiry=min(leased) if leased else None,
        )

    def start(self, step: Step, scope: str | None) -> WorkerHandle:
        outcome = self.outcomes[self.started % len(self.outcomes)]
        self.started += 1
        self.expire()
        item = next((at for at, state in enumerate(self.state) if state == "open"), None)
        if item is not None and outcome != "refuse":
            self.state[item] = "leased"
            self.until[item] = self.now + 600
            self.leases.append(self.now)
        handle = WorkerHandle(id=str(self.started), step=step, scope=scope)
        self.workers[handle.id] = (1, outcome, item)
        return handle

    def running(self) -> Sequence[WorkerHandle]:
        return [
            WorkerHandle(id=name, step=Step.MARK, scope=None) for name, (left, _, _) in self.workers.items() if left > 0
        ]

    def wait(self, seconds: float) -> None:
        self.now += seconds
        for name, (left, outcome, item) in list(self.workers.items()):
            if left > 0 and outcome == "finish" and item is not None and self.state[item] == "leased":
                self.state[item] = "done"
            self.workers[name] = (0, outcome, item)
        if self.started > 10_000:
            raise AssertionError("the supervisor did not stop")


@settings(max_examples=60, deadline=None)
@given(
    items=st.integers(0, 6),
    attempts=st.integers(1, 4),
    outcomes=st.lists(st.sampled_from(["finish", "die", "refuse"]), min_size=1, max_size=8),
)
def test_supervisor_starts_are_bounded_by_items_attempts_and_restarts(
    items: int, attempts: int, outcomes: list[str]
) -> None:
    """
    Arrange: a generated number of items, a max attempts setting, and generated worker outcomes: finish the item,
    die holding its lease, or exit without leasing.
    Act: supervise a simulated queue with leases that expire.
    Assert: the supervisor stops; unless the step was stopped, no work is open or leased and every item is done or
    failed; the starts that took a lease are at most items times max attempts; and all starts are bounded by that
    number and the restart limit.
    """
    world = World(items, attempts, outcomes)
    done = supervise(world, look=world.look, wait=world.wait, now=lambda: world.now, leased=world.leased)
    if Step.MARK not in done.stopped:
        assert done.remaining.texts.open == 0 and done.remaining.texts.leased == 0, f"stopped with {done}"
        assert set(world.state) <= {"done", "failed"}, f"states {world.state}"
    assert len(world.leases) <= items * attempts, f"{len(world.leases)} leasing starts for {items} items"
    assert world.started <= (items * attempts + 1) * 3, f"{world.started} starts"


@pytest.mark.parametrize(("expiry", "now"), [(700.0, 100.0), (50.0, 40.0)])
def test_with_only_leased_work_the_supervisor_waits_for_the_earliest_expiry(expiry: float, now: float) -> None:
    """
    Arrange: a remaining count with leased work only, no open work, no running worker, and an earliest expiry.
    Act: supervise, with a wait that records its length and then reports nothing left.
    Assert: it starts no worker and waits at least until the earliest expiry.
    """
    fake = FakeLauncher(0)
    seen = iter([Remaining(texts=Counts(leased=1), names=Counts(), entities=Counts(), next_expiry=expiry)])
    waits: list[float] = []
    done = Remaining(texts=Counts(), names=Counts(), entities=Counts())
    supervise(fake, look=lambda: next(seen, done), wait=waits.append, now=lambda: now, leased=lambda _, __: True)
    assert fake.started == []
    assert waits and waits[0] >= expiry - now, f"waits {waits}"


@pytest.mark.parametrize(("step", "scope"), [(Step.MARK, None), (Step.CLASSIFY, "Q5")])
def test_the_claude_code_launcher_starts_a_headless_session_for_the_step(
    mocker: MockerFixture, step: Step, scope: str | None
) -> None:
    """
    Arrange: a Claude Code launcher with process start mocked.
    Act: start a worker for a step.
    Assert: it starts one headless session whose prompt names the step and the scope, and lists it as running.
    """
    started = mocker.patch("data_atlas.supervisor.subprocess.Popen")
    started.return_value.poll.return_value = None
    handle = ClaudeCode().start(step, scope)
    [call] = started.call_args_list
    command: list[str] = call.args[0]
    assert command[:2] == ["claude", "-p"], f"command {command}"
    assert step.value in command[2] and (scope is None or scope in command[2]), f"prompt {command[2]}"
    assert handle.step == step and handle.scope == scope


@pytest.mark.parametrize(
    ("open_scopes", "expected"),
    [([OpenScope("Q3", 2), OpenScope("Q4", 5)], "Q4"), ([OpenScope("Q9", 1), OpenScope("Q8", 1)], "Q9")],
)
def test_the_most_open_picker_picks_the_scope_with_the_most_open_work(
    open_scopes: list[OpenScope], expected: str
) -> None:
    """
    Arrange: scopes with counts of open work.
    Act: pick a scope with the most_open picker.
    Assert: it returns the scope with the largest count, and the first listed on a tie.
    """
    assert MostOpen().pick(open_scopes) == expected


@pytest.mark.parametrize(
    ("setting", "value", "make"),
    [("DATA_ATLAS_LAUNCHER", "cloud", "launcher"), ("DATA_ATLAS_SCOPE_PICKER", "random", "picker")],
)
def test_an_unknown_implementation_setting_is_refused(
    monkeypatch: pytest.MonkeyPatch, setting: str, value: str, make: str
) -> None:
    """
    Arrange: a launcher or scope picker setting that names no implementation.
    Act: build the implementation.
    Assert: it raises ValueError that names the setting.
    """
    monkeypatch.setenv(setting, value)
    with pytest.raises(ValueError, match=setting):
        {"launcher": launcher, "picker": picker}[make]()


@pytest.mark.parametrize(
    ("restarts", "gap", "expected"), [("3", 5.0, [Step.MARK]), ("2", 5.0, [Step.MARK]), ("3", 200.0, [])]
)
def test_a_step_whose_workers_end_without_a_lease_is_stopped_by_restart_intensity(
    monkeypatch: pytest.MonkeyPatch, restarts: str, gap: float, expected: list[Step]
) -> None:
    """
    Arrange: open work that never shrinks, workers that end after one tick without taking a lease, a restart limit,
    a 300 second window, and a time between starts.
    Act: supervise, with a step limit on the run.
    Assert: when the limit of ends falls inside the window, the supervisor stops starting the step after that many
    starts and reports it; when the ends are spread past the window, it keeps starting.
    """
    monkeypatch.setenv("DATA_ATLAS_MAX_RESTARTS", restarts)
    monkeypatch.setenv("DATA_ATLAS_RESTART_SECONDS", "300")
    fake = FakeLauncher(1)
    clock = [0.0]
    left = Remaining(texts=Counts(open=1), names=Counts(), entities=Counts())

    def wait(seconds: float) -> None:
        clock[0] += seconds
        fake.tick()
        if len(fake.started) > 20:
            raise StopIteration

    def run() -> list[Step]:
        try:
            return supervise(
                fake, look=lambda: left, wait=wait, now=lambda: clock[0], leased=lambda _, __: False, interval=gap
            ).stopped
        except StopIteration:
            return []

    found = run()
    assert found == expected, f"stopped {found} after {len(fake.started)} starts"
    if expected:
        assert len(fake.started) == int(restarts), f"{len(fake.started)} starts"
