import importlib
import json
from pathlib import Path

import pytest
from pydantic import JsonValue
from rdflib.namespace import SKOS

from data_atlas import model, questions
from data_atlas.store import Workspace
from data_atlas.write import write

from . import compare
from .asks import fits, rows_of
from .corpus import load_cases
from .harness import run, swap
from .replay import load_replay


def opened(name: str, work: Path) -> Workspace:
    loaded = load_cases()[name]
    replay = load_replay(loaded)
    assert replay is not None
    run(loaded, replay, work)
    return Workspace(work / "workspace")


def asked(workspace: Workspace, subject: str, view: str, policy: list[str] | None = None) -> dict[str, JsonValue]:
    tool = importlib.import_module("data_atlas.answer")
    return tool.answer(workspace, subject, view, policy=policy).model_dump(mode="json")


def test_unsettled_answer_stores_one_question(tmp_path: Path) -> None:
    workspace = opened("conflict-ties", tmp_path / "work")
    before = questions.groups(workspace)
    asked(workspace, "order_date", "meaning")
    after = questions.groups(workspace)
    asked(workspace, "order_date", "meaning")
    again = questions.groups(workspace)
    new = [group for group in after if group not in before]
    assert [label for group in new for label in group.labels if "order_date" in label]
    assert len(again) == len(after)


def test_unknown_comparison_is_refused(tmp_path: Path) -> None:
    workspace = opened("conflict-ties", tmp_path / "work")
    with pytest.raises(ValueError):
        asked(workspace, "order_date", "meaning", policy=["no-such-comparison"])


def test_new_view_is_a_file(tmp_path: Path) -> None:
    workspace = opened("conflict-ties", tmp_path / "work")
    (workspace.root / "views").mkdir(exist_ok=True)
    (workspace.root / "views" / "definitions-only.rq").write_text(
        "SELECT ?value WHERE {\n    VALUES ?node { NODES }\n    GRAPH ?statement { ?node skos:definition ?value }\n}\n"
    )
    rows = rows_of(asked(workspace, "order_date", "definitions-only"))
    assert all(any(fits({"value": value}, row) for row in rows) for value in ["order was paid", "order shipped"])


def test_new_comparison_is_a_file(tmp_path: Path) -> None:
    workspace = opened("conflict-ties", tmp_path / "work")
    (workspace.root / "policy").mkdir(exist_ok=True)
    (workspace.root / "policy" / "from-faq.rq").write_text(
        "ASK {\n    STATEMENT prov:wasDerivedFrom/oa:hasSource/dct:identifier ?id\n"
        '    FILTER (CONTAINS(STR(?id), "fulfilment-faq"))\n}\n'
    )
    dumped = asked(workspace, "order_date", "meaning", policy=["from-faq"])
    rows = rows_of(dumped)
    assert dumped.get("policy") == ["from-faq"]
    assert fits({"value": "date the order shipped", "unsettled": False}, rows[0])


def kind_labels() -> dict[str, str]:
    vocab = compare.load(Path(__file__).resolve().parents[1] / "vocab" / "change-kind.jsonld")
    notations = {s: str(o) for s, p, o, _ in vocab.quads() if p == SKOS.notation}
    return {notations[s]: str(o) for s, p, o, _ in vocab.quads() if p == SKOS.prefLabel and s in notations}


@pytest.mark.parametrize(
    ("name", "path"),
    [
        ("knock-on", "replay/withdraw.jsonld"),
        ("change-refused", "replay/dispute.jsonld"),
        ("history-and-withdrawal", "replay/lena-3.jsonld"),
        ("undo-withdrawal", "replay/undo.jsonld"),
    ],
)
def test_change_echo_names_the_kind(name: str, path: str, tmp_path: Path) -> None:
    loaded = load_cases()[name]
    replay = load_replay(loaded)
    assert replay is not None
    result = run(loaded, replay, tmp_path / "work")
    workspace = Workspace(tmp_path / "work" / "workspace")
    raw = swap(json.loads((loaded.root / path).read_text()), result.seen[path])
    written = write(workspace, model.Document.model_validate(raw).graph, dry_run=True, labels=result.labels)
    changes = [change for outcome in written.graphs for change in outcome.changes]
    assert changes
    assert [change.kind for change in changes if kind_labels()[change.kind] not in change.text] == []
