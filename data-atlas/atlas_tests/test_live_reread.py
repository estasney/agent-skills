from pathlib import Path

import pytest

from data_atlas import model
from data_atlas.write import write

from .live import ask, lineage, live, live_graphs, proposed_tie, stated_tie
from .people import meanings


@pytest.mark.parametrize("tie", ["stated", "proposed"])
def test_live_reread_with_a_new_statement_keeps_one_node_each(tmp_path: Path, tie: str) -> None:
    workspace = live(tmp_path)
    more = {"stated": stated_tie, "proposed": proposed_tie}[tie](workspace)
    graphs = [*live_graphs(workspace), *more]
    written = write(workspace, model.Document.model_validate({"@context": {}, "@graph": graphs}).graph)
    outcomes = [outcome.outcome for outcome in written.graphs]
    assert outcomes == [*["unchanged"] * len(live_graphs(workspace)), "stored"], outcomes
    found = ask(workspace, "revenue excluding tax", "meaning")
    assert len(meanings(found)) == 1, found.text
    assert "same name: revenue excluding tax" not in found.text, found.text
    assert "Fact.Sale" in lineage(workspace)[0]
    staging = ask(workspace, "Integration.Sale_Staging", "derivation")
    assert "2 of the same name" not in staging.text and "3 of the same name" not in staging.text, staging.text
