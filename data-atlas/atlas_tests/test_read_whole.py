from datetime import time
from pathlib import Path

from data_atlas import forms
from data_atlas.mcp import read_source
from data_atlas.report import report

from .live import TRANSCRIPT, live

CLAIM = "I took profit as revenue minus tax."


def test_relative_path_is_read_from_the_folder_that_holds_the_workspace(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "glossary.md").write_text("Churn means no order in 60 days.\n")
    added = read_source(str(tmp_path / ".atlas"), "docs/glossary.md", "document")
    assert added.state == "new", added
    assert added.identifier == "docs/glossary.md"


def test_missing_relative_path_is_still_missing(tmp_path: Path) -> None:
    added = read_source(str(tmp_path / ".atlas"), "docs/none.md", "document")
    assert added.state == "missing" and added.identifier == "docs/none.md"


def test_unquoted_lists_each_claim_until_a_form_quotes_it(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    before = [row.why for row in report(workspace, "unquoted").rows if not isinstance(row, dict)]
    assert CLAIM in before
    assert (
        "Revenue excluding tax is the extended price of the invoice line minus the tax amount of that line."
        not in before
    )
    forms.recorded(
        workspace,
        [
            forms.Meaning(
                source=TRANSCRIPT,
                quote=CLAIM,
                at=time(0, 3, 52),
                said_by="Devon Pike",
                term="profit",
                says="definition",
            )
        ],
    )
    after = [row.why for row in report(workspace, "unquoted").rows if not isinstance(row, dict)]
    assert CLAIM not in after
    assert len(after) == len(before) - 1
