from pathlib import Path

import pytest
from pydantic import JsonValue

from data_atlas import model
from data_atlas.store import Workspace
from data_atlas.write import write

from .live import SOFTWARE, ask, lineage, live, live_graphs, open_questions, proposed_tie, stated_tie


def withdrawn(statement: str) -> JsonValue:
    return {
        "@id": "_:s_replaced",
        "prov:wasAttributedTo": SOFTWARE,
        "prov:wasDerivedFrom": "_:s_tie",
        "dct:description": "Replaced by the link from revenue excluding tax to where it is held",
        "@graph": [
            {
                "@id": statement,
                "prov:wasInvalidatedBy": {
                    "@type": "prov:Activity",
                    "prov:wasAssociatedWith": SOFTWARE,
                    "prov:endedAtTime": "2026-12-14T21:00:00Z",
                    "dct:description": "Replaced by the link from revenue excluding tax to where it is held",
                },
            }
        ],
    }


def replaced(workspace: Workspace, tie: str) -> list[str]:
    first = write(workspace, model.Document.model_validate({"@context": {}, "@graph": live_graphs(workspace)}).graph)
    made = {"stated": stated_tie, "proposed": proposed_tie}[tie](workspace)
    graphs = [*made, withdrawn(first.labels["_:s_link"])]
    written = write(
        workspace, model.Document.model_validate({"@context": {}, "@graph": graphs}).graph, labels=first.labels
    )
    return [outcome.outcome for outcome in written.graphs]


@pytest.mark.parametrize("tie", ["stated", "proposed"])
def test_live_replaced_topic_link_asks_nothing(tmp_path: Path, tie: str) -> None:
    workspace = live(tmp_path)
    assert open_questions(workspace, "topic")
    assert replaced(workspace, tie) == ["stored", "stored"]
    assert not open_questions(workspace, "topic")
    found = ask(workspace, "revenue excluding tax", "meaning")
    assert not [question for question in found.questions if "terms" in question], found.questions
    assert "Fact.Sale" in lineage(workspace)[0]


def test_live_stated_tie_leaves_only_the_staging_question(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    replaced(workspace, "stated")
    found = ask(workspace, "revenue excluding tax", "meaning")
    assert len(found.questions) == 1 and "Integration.Sale_Staging" in found.questions[0], found.questions


def test_live_proposed_tie_keeps_its_one_question(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    replaced(workspace, "proposed")
    assert len(open_questions(workspace, "tie")) == 1
    found = ask(workspace, "revenue excluding tax", "meaning")
    assert len([question for question in found.questions if "is held in" in question]) == 1, found.questions
