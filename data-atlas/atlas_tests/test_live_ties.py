from pathlib import Path

from .live import (
    ask,
    blocks,
    lineage,
    live,
    open_questions,
    proposed_tie,
    reply,
    session,
    staging_gap,
    staging_questions,
    stated_tie,
    unlinked,
)


def ties(found: list[str]) -> list[str]:
    return [question for question in found if "is held in" in question]


def test_live_stated_tie_starts_lineage_at_fact_sale(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    assert session(workspace, stated_tie(workspace)) == ["stored"]
    held = lineage(workspace)
    assert held[0] == "Fact.Sale", held
    assert [label for label in held if "Integration.Sale_Staging" in label], held
    assert not open_questions(workspace, "tie")


def test_live_meaning_derivation_is_only_its_chain(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    session(workspace, stated_tie(workspace))
    found = ask(workspace, "revenue excluding tax", "derivation")
    assert len(blocks(found)) == 1, found.text
    lines = blocks(found)[0]
    assert all(unlinked(line) for line in lines if "GetSaleUpdates" in line or "InvoiceLines" in line), lines
    assert staging_gap(found), found.missing
    assert len(staging_questions(found)) == 1, found.questions


def test_live_proposed_tie_asks_one_confirm_question(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    topics = len(open_questions(workspace, "topic"))
    assert session(workspace, proposed_tie(workspace)) == ["stored"]
    held = lineage(workspace)
    assert "Fact.Sale" in held[0] and "Total Excluding Tax" in held[0], held
    assert len(open_questions(workspace, "tie")) == 1
    assert len(open_questions(workspace, "topic")) == topics
    asked = ties(ask(workspace, "revenue excluding tax", "meaning").questions)
    assert len(asked) == 1, asked
    assert "Fact.Sale" in asked[0] and asked[0].endswith("?"), asked


def test_live_owner_confirms_the_proposed_tie(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    session(workspace, proposed_tie(workspace))
    reply(workspace, "tie", "resolved")
    assert not open_questions(workspace, "tie")
    assert "Fact.Sale" in lineage(workspace)[0]
    assert not ties(ask(workspace, "revenue excluding tax", "meaning").questions)


def test_live_owner_rejects_the_proposed_tie(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    session(workspace, proposed_tie(workspace))
    reply(workspace, "tie", "rejected")
    assert not open_questions(workspace, "tie")
    assert not lineage(workspace)
