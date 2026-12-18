import itertools
import subprocess
import time
from collections.abc import Callable, Sequence
from enum import StrEnum
from typing import Protocol

from data_atlas.classing import remaining_entities
from data_atlas.config import settings
from data_atlas.leases import Counts, earliest
from data_atlas.linking import remaining_names
from data_atlas.marking import remaining_texts
from data_atlas.store import Store, opened
from data_atlas.work import Closed, clock, prepared


class Step(StrEnum):
    MARK = "mark"
    LINK = "link"
    CLASSIFY = "classify"


class Remaining(Closed):
    texts: Counts
    names: Counts
    entities: Counts
    next_expiry: float | None = None


class WorkerHandle(Closed):
    id: str
    step: Step
    scope: str | None


class WorkerLauncher(Protocol):
    def start(self, step: Step, scope: str | None) -> WorkerHandle: ...

    def running(self) -> Sequence[WorkerHandle]: ...


def remaining(store: Store, scope: str | None) -> Remaining:
    now = clock()
    with store.transaction():
        prepared(store)
        return Remaining(
            texts=remaining_texts(store, scope, now),
            names=remaining_names(store, scope, now),
            entities=remaining_entities(store, scope, now),
            next_expiry=earliest(store, now),
        )


def counts(found: Remaining) -> dict[Step, Counts]:
    return {Step.MARK: found.texts, Step.LINK: found.names, Step.CLASSIFY: found.entities}


def prompt(step: Step, scope: str | None) -> str:
    where = "" if scope is None else f" with scope {scope}"
    return f"Use the data-atlas skill. Do the {step.value} step{where} until its lease tool reports nothing open."


class ClaudeCode:
    def __init__(self) -> None:
        self.workers: dict[str, tuple[WorkerHandle, subprocess.Popen[bytes]]] = {}
        self.numbers = itertools.count(1)

    def start(self, step: Step, scope: str | None) -> WorkerHandle:
        handle = WorkerHandle(id=f"{step.value}-{next(self.numbers)}", step=step, scope=scope)
        self.workers[handle.id] = (handle, subprocess.Popen(["claude", "-p", prompt(step, scope)]))
        return handle

    def running(self) -> Sequence[WorkerHandle]:
        return [handle for handle, process in self.workers.values() if process.poll() is None]


def launchers() -> dict[str, Callable[[], WorkerLauncher]]:
    return {"claude_code": ClaudeCode}


def launcher() -> WorkerLauncher:
    name = settings().launcher
    if name not in launchers():
        raise ValueError(f"DATA_ATLAS_LAUNCHER must be one of {sorted(launchers())}, not {name!r}")
    return launchers()[name]()


def checked() -> Remaining:
    store = opened()
    try:
        return remaining(store, None)
    finally:
        store.close()


def supervise(
    workers: WorkerLauncher,
    look: Callable[[], Remaining] = checked,
    wait: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
    interval: float = 5.0,
) -> Remaining:
    while True:
        found = look()
        left = counts(found)
        busy = {handle.step for handle in workers.running()}
        for step, count in left.items():
            if count.open and step not in busy:
                workers.start(step, None)
        running = bool(workers.running())
        if not running and not any(count.open or count.leased for count in left.values()):
            return found
        match found.next_expiry:
            case float() as expiry if not running and not any(count.open for count in left.values()):
                wait(max(expiry - now(), 0.0) + interval)
            case _:
                wait(interval)


def main() -> None:
    found = supervise(launcher())
    failed = {step.value: count.failed for step, count in counts(found).items() if count.failed}
    print(f"done; failed: {failed}" if failed else "done")
