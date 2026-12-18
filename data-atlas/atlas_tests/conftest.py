from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest

from data_atlas import classing, linking, marking, supervisor
from data_atlas.inventory import survey
from data_atlas.store import Store, opened


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "atlas" / "data-atlas.sqlite3"
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(path))
    return path


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    found = Clock(1_000_000.0)
    for module in (marking, linking, classing, supervisor):
        monkeypatch.setattr(module, "clock", found)
    return found


@pytest.fixture
def atlas(tmp_path: Path, database: Path) -> Iterator[Callable[[Mapping[str, str | bytes]], tuple[Store, str]]]:
    stores: list[Store] = []
    count = 0

    def make(files: Mapping[str, str | bytes]) -> tuple[Store, str]:
        nonlocal count
        count += 1
        repo = tmp_path / f"repo{count}"
        for name, text in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes(text.encode() if isinstance(text, str) else text)
        listed = survey(database, repo)
        store = opened(database)
        stores.append(store)
        return store, listed.source

    yield make
    for store in stores:
        store.close()
