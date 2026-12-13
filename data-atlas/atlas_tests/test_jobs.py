import importlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import JsonValue

from data_atlas import model
from data_atlas.sources import add_source, add_words
from data_atlas.store import Workspace
from data_atlas.write import write

from .asks import plain_problems, rows_of
from .harness import swap
from .jobs import Check, Job, Reopen, agent_dir, checks, jobs_root, load_jobs, rule_problems
from .replay import Read, Say, Write


def pending() -> set[tuple[str, str]]:
    return {
        ("ask-a-name", "profile"),
        ("ask-a-name", "ask-again"),
        ("ask-a-name", "questions"),
        ("ask-a-name", "read"),
        ("ask-a-name-many", "profile"),
        ("ask-a-name-none", "profile"),
        ("ask-a-name-one", "profile"),
        ("one-question-list", "read"),
        ("one-question-list", "reread"),
        ("tell-what-you-know", "before"),
        ("tell-what-you-know", "after-dana"),
        ("tell-what-you-know", "after-lee"),
        ("tell-what-you-know", "after-withdraw"),
    }


def called(workspace: Workspace, check: Check) -> dict[str, JsonValue]:
    match check.ask, check.report:
        case None, str() as view:
            tool = importlib.import_module("data_atlas.report")
            return tool.report(workspace, view).model_dump(mode="json")
        case ask, _ if ask is not None:
            tool = importlib.import_module("data_atlas.answer")
            found = tool.answer(workspace, ask.subject, ask.view, as_of=ask.as_of, policy=ask.policy)
            return found.model_dump(mode="json")
        case _:
            return {}


def attempt(workspace: Workspace, check: Check) -> tuple[dict[str, JsonValue], str | None]:
    try:
        return called(workspace, check), None
    except (ValueError, LookupError, TypeError, OSError) as error:
        return {}, f"{type(error).__name__}: {error}"


def ideal(name: str, job: Job, work: Path) -> dict[str, tuple[dict[str, JsonValue], str | None]]:
    root = jobs_root() / name
    files = work / "files"
    shutil.copytree(root / "sources", files / "sources")
    workspace = Workspace(work / "workspace")
    kinds = {source.path: source.kind for source in job.sources}
    served = {source.path: source.served_as for source in job.sources}
    versions: dict[str, str] = {}
    labels: dict[str, str] = {}
    results: dict[str, tuple[dict[str, JsonValue], str | None]] = {}
    for step in job.steps:
        match step:
            case Read(read=path):
                versions[path] = add_source(workspace, files / path, kinds[path], path).source
            case Say(say=path, who=who, when=when):
                named = served[path] or path
                versions[named] = add_words(workspace, (files / path).read_text(), who, when, named, kinds[path]).source
            case Write(write=path):
                raw = swap(json.loads((root / path).read_text()), versions)
                written = write(workspace, model.Document.model_validate(raw).graph, labels=labels)
                labels |= written.labels
                refused = [graph.label for graph in written.graphs if graph.outcome == "refused"]
                assert refused == [], f"{name} {path} refused {refused}"
            case Reopen():
                workspace.store.flush()
                del workspace
                workspace = Workspace(work / "workspace")
            case Check() as check:
                results[check.check] = attempt(workspace, check)
    return results


def agent(name: str, job: Job, base: Path) -> dict[str, tuple[dict[str, JsonValue], str | None]]:
    return {
        check.check: attempt(Workspace(base / name / check.check), check)
        for check in checks(job)
        if (base / name / check.check).is_dir()
    }


@pytest.fixture(scope="module")
def outcomes(tmp_path_factory: pytest.TempPathFactory) -> Callable[[str], dict[str, tuple[dict[str, JsonValue], str | None]]]:
    found: dict[str, dict[str, tuple[dict[str, JsonValue], str | None]]] = {}

    def get(name: str) -> dict[str, tuple[dict[str, JsonValue], str | None]]:
        job = load_jobs()[name]
        match found.get(name), agent_dir():
            case None, None:
                found[name] = ideal(name, job, tmp_path_factory.mktemp(name))
            case None, Path() as base:
                found[name] = agent(name, job, base)
            case _:
                pass
        return found[name]

    return get


def params() -> list[object]:
    return [
        pytest.param(
            name,
            check.check,
            id=f"{name}-{check.check}",
            marks=[pytest.mark.xfail(strict=True, reason="features 1 to 3 not built")]
            if (name, check.check) in pending() and agent_dir() is None
            else [],
        )
        for name, job in load_jobs().items()
        for check in checks(job)
    ]


@pytest.mark.parametrize(("name", "check_name"), params())
def test_job_check(
    name: str, check_name: str, outcomes: Callable[[str], dict[str, tuple[dict[str, JsonValue], str | None]]]
) -> None:
    job = load_jobs()[name]
    check = next(found for found in checks(job) if found.check == check_name)
    results = outcomes(name)
    assert check_name in results, f"no workspace for {name}/{check_name}"
    dumped, error = results[check_name]
    earlier = {key: value for key, (value, _) in results.items()}
    problems = [error] if error else rule_problems(check.rules, dumped, earlier) + plain_problems(dumped)
    assert problems == []


def shaped() -> dict[str, list[tuple[str, str]]]:
    tags: dict[str, list[tuple[str, str]]] = {}
    for name, job in load_jobs().items():
        for check in checks(job):
            match check.rules.shape:
                case str() as tag:
                    tags.setdefault(tag, []).append((name, check.check))
                case None:
                    pass
    return tags


@pytest.mark.parametrize(
    "tag",
    [
        pytest.param(tag, marks=[pytest.mark.xfail(strict=True, reason="features 1 to 3 not built")])
        if any(pair in pending() for pair in pairs) and agent_dir() is None
        else tag
        for tag, pairs in shaped().items()
    ],
)
def test_same_answer_shape(tag: str, outcomes: Callable[[str], dict[str, tuple[dict[str, JsonValue], str | None]]]) -> None:
    found = [outcomes(name)[check] for name, check in shaped()[tag]]
    assert all(error is None for _, error in found)
    tops = {frozenset(dumped) for dumped, _ in found}
    columns = {frozenset(key for row in rows_of(dumped) for key in row) for dumped, _ in found if rows_of(dumped)}
    assert len(tops) == 1
    assert len(columns) <= 1


def test_jobs_read_only_their_sources() -> None:
    problems = [
        (name, step.read)
        for name, job in load_jobs().items()
        for step in job.steps
        if isinstance(step, Read) and step.read not in {source.path for source in job.sources}
    ]
    problems += [
        (name, source.path)
        for name, job in load_jobs().items()
        for source in job.sources
        if not (jobs_root() / name / source.path).is_file()
    ]
    assert problems == []
