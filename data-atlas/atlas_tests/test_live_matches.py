from pathlib import Path

from .live import ask, block, blocks, live, staging_gap, staging_questions, unlinked


def test_live_name_groups_by_each_match(tmp_path: Path) -> None:
    found = ask(live(tmp_path), "Total Excluding Tax", "derivation")
    heads = [lines[0] for lines in blocks(found)]
    assert len(heads) == 3, found.text
    for table in ["Fact.Sale", "Integration.Sale_Staging", "GetSaleUpdates result"]:
        assert block(found, table), table


def test_live_fact_sale_chain_stops_at_staging(tmp_path: Path) -> None:
    found = ask(live(tmp_path), "Total Excluding Tax", "derivation")
    lines = block(found, "Fact.Sale")
    hop = [
        index
        for index, line in enumerate(lines)
        if "Fact.Sale" in line and "Integration.Sale_Staging" in line and "MigrateStagedSaleData" in line
    ]
    gap = [
        index
        for index, line in enumerate(lines)
        if "Integration.Sale_Staging" in line and "MigrateStagedSaleData" not in line and index > 0
    ]
    asked = [index for index, line in enumerate(lines) if line.endswith("?")]
    assert hop and gap and asked, found.text
    assert hop[0] < gap[-1], found.text
    assert len(asked) == 1, found.text
    assert staging_gap(found), found.missing
    assert len(staging_questions(found)) == 1, found.questions


def test_live_get_sale_updates_is_only_a_candidate(tmp_path: Path) -> None:
    found = ask(live(tmp_path), "Total Excluding Tax", "derivation")
    for lines in [block(found, "Fact.Sale"), block(found, "Integration.Sale_Staging")]:
        named = [line for line in lines if "GetSaleUpdates" in line or "InvoiceLines" in line]
        assert named, found.text
        assert all(unlinked(line) for line in named), named
    assert "GetSaleUpdates" in " ".join(staging_gap(found))


def test_live_table_start_shows_only_its_chain(tmp_path: Path) -> None:
    found = ask(live(tmp_path), "Fact.Sale", "derivation")
    assert len(blocks(found)) == 1, found.text
    lines = blocks(found)[0]
    assert [line for line in lines if "Integration.Sale_Staging" in line and "MigrateStagedSaleData" in line]
    assert all(unlinked(line) for line in lines if "GetSaleUpdates" in line or "InvoiceLines" in line), lines
    assert len(staging_questions(found)) == 1, found.questions
