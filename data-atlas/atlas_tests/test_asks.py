import importlib
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import JsonValue

from data_atlas import model
from data_atlas.store import Workspace
from data_atlas.write import write

from .asks import (
    Ask,
    Asks,
    answer_problems,
    case_texts,
    leaves,
    load_asks,
    plain_problems,
    row_problems,
    shape,
    values,
)
from .corpus import Loaded, load_cases
from .harness import run, swap
from .replay import load_replay
from .test_corpus import all_criteria
from .test_engine import built


def due() -> dict[str, int]:
    return {"answers": 6, "reports": 7, "echo": 6}


def asked() -> dict[str, tuple[Loaded, Asks]]:
    return {name: (loaded, found) for name, loaded in load_cases().items() if (found := load_asks(loaded)) is not None}


def listed(asks: Asks, kind: str) -> list[Ask]:
    match kind:
        case "answers":
            return asks.answers
        case _:
            return asks.reports


def flag(kind: str) -> list[pytest.MarkDecorator]:
    return [pytest.mark.xfail(strict=True, reason=f"due in PR {due()[kind]}")] if due()[kind] > built() else []


def params(kind: str) -> list[object]:
    return [
        pytest.param(name, ask.name, marks=flag(kind), id=f"{name}-{ask.name}")
        for name, (_, asks) in asked().items()
        for ask in listed(asks, kind)
    ]


def find(name: str, kind: str, ask_name: str) -> Ask:
    return next(ask for ask in listed(asked()[name][1], kind) if ask.name == ask_name)


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], Workspace]:
    opened: dict[str, Workspace] = {}

    def get(name: str) -> Workspace:
        match opened.get(name):
            case None:
                loaded = load_cases()[name]
                replay = load_replay(loaded)
                assert replay is not None
                work = tmp_path_factory.mktemp(name)
                run(loaded, replay, work)
                opened[name] = Workspace(work / "workspace")
                return opened[name]
            case found:
                return found

    return get


def answered(workspace: Workspace, ask: Ask) -> dict[str, JsonValue]:
    tool = importlib.import_module("data_atlas.answer")
    found = tool.answer(workspace, ask.subject, ask.view, as_of=ask.as_of, policy=ask.policy)
    return found.model_dump(mode="json")


def reported(workspace: Workspace, ask: Ask) -> dict[str, JsonValue]:
    tool = importlib.import_module("data_atlas.report")
    return tool.report(workspace, ask.view, as_of=ask.as_of).model_dump(mode="json")


@pytest.mark.parametrize(("name", "ask_name"), params("answers"))
def test_answer(name: str, ask_name: str, workspace: Callable[[str], Workspace]) -> None:
    ask = find(name, "answers", ask_name)
    dumped = answered(workspace(name), ask)
    problems = answer_problems(ask, dumped) + plain_problems(dumped)
    match ask.same_values_as:
        case None:
            pass
        case other:
            compared = answered(workspace(name), find(name, "answers", other))
            problems += [] if values(compared) == values(dumped) else [f"values differ from {other}"]
    match ask.shape:
        case None:
            pass
        case tag:
            peers = [peer for peer in asked()[name][1].answers if peer.shape == tag]
            shapes = {frozenset(found) for peer in peers for found in shape(answered(workspace(name), peer))}
            problems += [] if len(shapes) == 1 else [f"rows of {tag} differ in parts: {sorted(map(sorted, shapes))}"]
    assert problems == []


@pytest.mark.parametrize(("name", "ask_name"), params("reports"))
def test_report(name: str, ask_name: str, workspace: Callable[[str], Workspace]) -> None:
    ask = find(name, "reports", ask_name)
    dumped = reported(workspace(name), ask)
    assert row_problems(ask, dumped) + plain_problems(dumped) == []


def echo_cases() -> list[object]:
    return [
        pytest.param(name, path, wanted, marks=flag("echo"), id=f"{name}-{Path(path).stem}")
        for name, path, wanted in [
            ("knock-on", "replay/withdraw.jsonld", ["Ines Costa", "it describes the old loader", "etl-wiki.md"]),
            ("change-refused", "replay/dispute.jsonld", ["Kai Berg", "Finance pays in 10 days"]),
            ("history-and-withdrawal", "replay/lena-3.jsonld", ["Lena Vogt", "aktiver Kunde"]),
            ("undo-withdrawal", "replay/undo.jsonld", ["Ana Ruiz", "Me equivoqué", "faq-antigua.md"]),
        ]
    ]


@pytest.mark.parametrize(("name", "path", "wanted"), echo_cases())
def test_change_echo_is_plain_words(name: str, path: str, wanted: list[str], tmp_path: Path) -> None:
    loaded = load_cases()[name]
    replay = load_replay(loaded)
    assert replay is not None
    result = run(loaded, replay, tmp_path / "work")
    opened = Workspace(tmp_path / "work" / "workspace")
    raw = swap(json.loads((loaded.root / path).read_text()), result.seen[path])
    written = write(opened, model.Document.model_validate(raw).graph, dry_run=True, labels=result.labels)
    dumped = [change.model_dump().get("text") for outcome in written.graphs for change in outcome.changes]
    texts = [text for text in dumped if isinstance(text, str)]
    assert texts
    assert [text for text in wanted if not any(text in found for found in texts)] == []
    assert plain_problems(list(texts)) == []


def test_asks_name_only_what_the_case_holds() -> None:
    held = {name: case_texts(loaded) for name, (loaded, _) in asked().items()}
    unknown = [
        (name, ask.name, text)
        for name, (_, asks) in asked().items()
        for ask in [*asks.answers, *asks.reports]
        for text in [
            *(leaf for leaf in leaves([*ask.rows, *ask.absent, *(ask.missing or [])]) if isinstance(leaf, str)),
            *(text for pair in ask.before for text in pair),
            *([ask.subject] if ask.subject else []),
        ]
        if text not in held[name]
    ]
    assert unknown == []


def test_asks_are_well_formed() -> None:
    problems = [
        (name, ask.name)
        for name, (_, asks) in asked().items()
        for ask in [*asks.answers, *asks.reports]
        if not set(ask.criteria) <= all_criteria() or (ask.same_values_as and ask.same_values_as == ask.name)
    ]
    names = [
        (name, ask.name) for name, (_, asks) in asked().items() for ask in [*asks.answers, *asks.reports]
    ]
    assert problems == []
    assert len(names) == len(set(names))
    assert all(load_replay(loaded) is not None for loaded, _ in asked().values())
    assert all(ask.subject for _, asks in asked().values() for ask in asks.answers)


def stored_texts(name: str, work: Path) -> set[str]:
    loaded = load_cases()[name]
    replay = load_replay(loaded)
    assert replay is not None
    document = run(loaded, replay, work).document
    return {leaf for leaf in leaves(document.model_dump(mode="json", by_alias=True)) if isinstance(leaf, str)}


@pytest.mark.parametrize("name", [name for name, (_, asks) in asked().items() if asks.answers])
def test_answers_ask_about_stored_things(name: str, tmp_path: Path) -> None:
    held = stored_texts(name, tmp_path / "work")
    asks = asked()[name][1].answers
    subjects = [ask.subject for ask in asks if not ask.empty and ask.subject not in held]
    found = [row.get("value") for ask in asks for row in ask.rows if isinstance(row, dict)]
    unheld = [value for value in found if isinstance(value, str) and not any(value in text for text in held)]
    assert (subjects, unheld) == ([], [])
