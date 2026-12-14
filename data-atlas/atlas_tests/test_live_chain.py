from pathlib import Path

import pytest

from .live import ask, blocks, live, proposed_tie, session, stated_tie, unlinked


def chain(tmp_path: Path, tie: str) -> list[str]:
    workspace = live(tmp_path)
    session(workspace, {"stated": stated_tie, "proposed": proposed_tie}[tie](workspace))
    found = ask(workspace, "revenue excluding tax", "meaning")
    match [lines for lines in blocks(found) if lines[0].startswith("From revenue excluding tax")]:
        case [lines]:
            return lines[1:]
        case other:
            raise AssertionError((other, found.text))


@pytest.mark.parametrize("tie", ["stated", "proposed"])
def test_live_meaning_reads_one_hop_per_line(tmp_path: Path, tie: str) -> None:
    lines = chain(tmp_path, tie)
    assert len(lines) == 4, lines
    held, moved, stop, question = lines
    assert held.startswith("revenue excluding tax") and "Fact.Sale" in held, held
    assert moved.startswith("Fact.Sale.Total Excluding Tax <- Integration.Sale_Staging.Total Excluding Tax"), moved
    assert "MigrateStagedSaleData" in moved, moved
    assert stop.startswith("Integration.Sale_Staging.Total Excluding Tax"), stop
    assert unlinked(stop) and "GetSaleUpdates" in stop and "Sales.InvoiceLines" in stop, stop
    assert question.endswith("?") and "Integration.Sale_Staging" in question, question


def test_live_stated_hop_cites_tomas_quote_source(tmp_path: Path) -> None:
    held = chain(tmp_path, "stated")[0]
    assert "corpus/transcripts/metrics-review.md" in held, held


def test_live_proposed_hop_says_it_is_proposed(tmp_path: Path) -> None:
    held = chain(tmp_path, "proposed")[0]
    assert "Fact.Sale.Total Excluding Tax" in held, held
    assert "proposed" in held.lower(), held
