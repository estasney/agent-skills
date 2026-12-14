from pathlib import Path

from pydantic import JsonValue

from data_atlas.answer import answer
from data_atlas.store import Workspace

from .harness import run
from .live import TOMAS
from .people import Room
from .test_engine import replayed
from .test_live_quoted_links import live6, statement_of

COLUMN = "[Total Excluding Tax]  DECIMAL (18, 2) NOT NULL"
ASK = (
    "An input of revenue excluding tax was withdrawn: Fact.Sale.Total Excluding Tax. "
    "Does revenue excluding tax still hold?"
)


def withdraw_column(workspace: Workspace) -> None:
    reason = "That column statement came from an old copy of the table"
    graph: list[JsonValue] = [
        {
            "@id": statement_of(workspace, COLUMN),
            "prov:wasInvalidatedBy": {
                "@type": "prov:Activity",
                "prov:wasAssociatedWith": TOMAS,
                "prov:endedAtTime": "2026-12-14T22:50:00Z",
                "dct:description": reason,
            },
        }
    ]
    Room(workspace).say("Tomas Reyes", f"Withdraw the Fact.Sale column statement. {reason}.", graph)


def test_live6_lost_input_question_names_both_ends(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    withdraw_column(workspace)
    found = answer(workspace, "revenue excluding tax", "meaning")
    assert ASK in found.questions, found.questions


def test_live6_lost_input_question_has_no_blank_names(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    withdraw_column(workspace)
    found = answer(workspace, "revenue excluding tax", "meaning")
    asks = [question for question in found.questions if "was withdrawn" in question]
    assert asks, found.questions
    assert not [question for question in asks if "  " in question or "of  " in question or ": ." in question], asks


def test_knock_on_lost_input_question_names_both_ends(tmp_path: Path) -> None:
    loaded, replay = replayed()["knock-on"]
    run(loaded, replay, tmp_path / "work")
    found = answer(Workspace(tmp_path / "work" / "workspace"), "stock_daily", "derivation")
    asks = [question for question in found.questions if "was withdrawn" in question]
    assert asks == ["An input of stock_daily was withdrawn: stock_raw. Does stock_daily still hold?"], asks
