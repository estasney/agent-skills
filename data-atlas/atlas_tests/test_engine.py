import json
from pathlib import Path

import pytest
from rdflib import Dataset

from data_atlas import model
from data_atlas.store import Workspace, dump, export_document
from data_atlas.write import write

from . import compare, test_corpus, test_endings
from .corpus import Loaded, load_cases
from .harness import Run, run, swap
from .replay import Replay, Write, load_replay


def built() -> int:
    return 3


def due() -> dict[str, int]:
    return {
        "knock-on": 3,
        "question-sightings": 4,
        "history-and-withdrawal": 3,
        "undo-withdrawal": 3,
        "others-change": 3,
        "local-and-missing-time": 3,
        "reread-and-answer": 4,
    }


def replayed() -> dict[str, tuple[Loaded, Replay]]:
    return {
        name: (loaded, found) for name, loaded in load_cases().items() if (found := load_replay(loaded)) is not None
    }


def flagged() -> list[object]:
    return [
        pytest.param(name, marks=pytest.mark.xfail(strict=True, reason=f"due in PR {due()[name]}"))
        if due().get(name, built()) > built()
        else name
        for name in replayed()
    ]


def checks(loaded: Loaded, output: Dataset, name: str) -> list[str]:
    calls = [
        lambda: test_corpus.test_required(loaded, output),
        lambda: test_corpus.test_alternatives(loaded, output),
        lambda: test_corpus.test_forbidden(loaded, output),
        lambda: test_corpus.test_once(loaded, output),
        lambda: test_corpus.test_absent_literals(loaded, output),
        lambda: test_corpus.test_every_statement_has_evidence(loaded, output),
        lambda: test_corpus.test_no_number_on_statements(output),
        lambda: test_corpus.test_only_adopted_terms(output),
        lambda: test_corpus.test_output_loads_as_rdf(output),
        lambda: test_endings.test_every_ending_names_its_cause(name),
    ]
    failures: list[str] = []
    for call in calls:
        try:
            call()
        except AssertionError as error:
            failures.append(str(error).splitlines()[0])
    return failures


@pytest.mark.parametrize("name", flagged())
def test_case_passes(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    loaded, replay = replayed()[name]
    result: Run = run(loaded, replay, tmp_path / "work")
    (tmp_path / f"{name}.jsonld").write_text(dump(result.document))
    monkeypatch.setenv("ATLAS_OUTPUT", str(tmp_path))
    output = compare.load(tmp_path / f"{name}.jsonld")
    assert (result.problems, checks(loaded, output, name)) == ([], [])


def statements(document: model.Document) -> set[str]:
    return {graph.node_id for graph in document.graph if graph.node_id.startswith("urn:atlas:statement:")}


@pytest.mark.parametrize("name", list(replayed()))
def test_rewrite_adds_nothing(name: str, tmp_path: Path) -> None:
    loaded, replay = replayed()[name]
    result = run(loaded, replay, tmp_path / "work")
    workspace = Workspace(tmp_path / "work" / "workspace")
    outcomes: set[str] = set()
    labels: dict[str, str] = {}
    for step in (step for step in replay.steps if isinstance(step, Write) and step.outcome == "stored"):
        raw = swap(json.loads((loaded.root / step.write).read_text()), result.seen[step.write])
        written = write(workspace, model.Document.model_validate(raw).graph, labels=labels)
        labels |= written.labels
        outcomes |= {graph.outcome for graph in written.graphs}
    assert outcomes <= {"unchanged"}
    assert statements(export_document(workspace)) == statements(result.document)


def test_dry_run_stores_nothing(tmp_path: Path) -> None:
    loaded, replay = replayed()["change-refused"]
    result = run(loaded, replay, tmp_path / "work")
    workspace = Workspace(tmp_path / "work" / "workspace")
    before = export_document(workspace)
    raw = swap(json.loads((loaded.root / "replay/withdraw-without-reason.jsonld").read_text()), result.versions)
    written = write(workspace, model.Document.model_validate(raw).graph, dry_run=True, labels=result.labels)
    assert [graph.causes for graph in written.graphs] == [["no-reason"]]
    assert export_document(workspace) == before
