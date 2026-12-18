from collections.abc import Sequence

import pytest
from pytest_mock import MockerFixture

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
    return [Remaining(texts=texts, names=names, entities=entities) for texts, names, entities in counts]


@pytest.mark.parametrize(
    ("counts", "lives", "expected"),
    [
        ([(2, 0, 0), (1, 1, 0), (0, 0, 1), (0, 0, 0)], 1, [Step.MARK, Step.MARK, Step.LINK, Step.CLASSIFY]),
        ([(1, 1, 1), (1, 1, 1), (0, 0, 0), (0, 0, 0)], 5, [Step.MARK, Step.LINK, Step.CLASSIFY]),
    ],
)
def test_the_supervisor_starts_one_worker_per_step_with_work_until_no_work_is_left(
    counts: list[tuple[int, int, int]], lives: int, expected: list[Step]
) -> None:
    """
    Arrange: a fake launcher whose workers run for a number of ticks, and a sequence of remaining counts.
    Act: supervise until it returns.
    Assert: it starts a worker for each step with work when no worker of that step runs, and returns when every
    count is zero and no worker runs.
    """
    fake = FakeLauncher(lives)
    seen = iter([*looked(counts), *looked([(0, 0, 0)] * 10)])

    def wait(_: float) -> None:
        fake.tick()

    supervise(fake, look=lambda: next(seen), wait=wait)
    assert fake.started == expected, f"started {fake.started}"
    assert fake.running() == []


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
