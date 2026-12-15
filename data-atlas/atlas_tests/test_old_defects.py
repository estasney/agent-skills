from pathlib import Path

from pydantic import JsonValue

from data_atlas.answer import answer
from data_atlas.asking import described
from data_atlas.questions import surface
from data_atlas.report import Finding, report
from data_atlas.store import Workspace

from .live import TOMAS
from .people import Room
from .test_live_quoted_links import (
    STEP,
    false_link,
    insert_select,
    lines,
    live6,
    self_load,
    send,
    statement_of,
    withdrawn,
)


def healed(tmp_path: Path) -> Workspace:
    workspace = live6(tmp_path)
    send(workspace, [self_load(workspace), withdrawn(false_link(workspace))])
    return workspace


def withdraw_self_load(workspace: Workspace) -> None:
    reason = "That procedure was not part of the load"
    graph: list[JsonValue] = [
        {
            "@id": statement_of(workspace, insert_select(workspace)),
            "prov:wasInvalidatedBy": {
                "@type": "prov:Activity",
                "prov:wasAssociatedWith": TOMAS,
                "prov:endedAtTime": "2026-12-14T23:15:00Z",
                "dct:description": reason,
            },
        }
    ]
    Room(workspace).say("Tomas Reyes", f"Withdraw the copy step. {reason}.", graph)


def test_step_that_reads_and_writes_the_same_table_is_not_a_hop(tmp_path: Path) -> None:
    workspace = healed(tmp_path)
    for subject, view in [("Fact.Sale", "derivation"), ("revenue excluding tax", "meaning")]:
        found = lines(answer(workspace, subject, view))
        assert not [line for line in found if line.startswith("Fact.Sale <- Fact.Sale")], found


def test_withdrawing_the_input_of_a_withdrawal_raises_no_question(tmp_path: Path) -> None:
    workspace = healed(tmp_path)
    withdraw_self_load(workspace)
    asked = [ask for found in described(workspace, surface(workspace, asked=True)) for ask in found.asks]
    assert not [ask for ask in asked if ask.kind == "lost-input"], asked


def flagged(workspace: Workspace) -> list[Finding]:
    return [
        row
        for row in report(workspace, "links").rows
        if isinstance(row, Finding) and row.why and "source does not name" in row.why
    ]


def test_link_to_a_step_the_source_does_not_name_is_flagged(tmp_path: Path) -> None:
    found = flagged(live6(tmp_path))
    assert [row.why for row in found] == [f"source does not name {STEP}"], found


def test_links_with_a_named_step_are_not_flagged(tmp_path: Path) -> None:
    found = [row.what or "" for row in flagged(live6(tmp_path))]
    assert not [what for what in found if "GetSaleUpdates" in what or "MigrateStagedSaleData" in what], found
