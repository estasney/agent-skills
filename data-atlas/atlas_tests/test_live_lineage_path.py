from pathlib import Path

import pytest

from data_atlas.answer import answer
from data_atlas.store import Workspace

from .people import meanings
from .test_live_quoted_links import false_link, live6, self_load, send, withdrawn

PATH = ["Fact.Sale.Total Excluding Tax", "Integration.Sale_Staging.Total Excluding Tax"]
TABLES = ["Fact.Sale", "Integration.Sale_Staging"]


def fixed(workspace: Workspace) -> Workspace:
    send(workspace, [self_load(workspace), withdrawn(false_link(workspace))])
    return workspace


def hops(workspace: Workspace) -> list[str]:
    found = answer(workspace, "revenue excluding tax", "meaning")
    pairs = [
        [end.split(" via ")[0].strip() for end in line.strip().split(" <- ")]
        for line in found.text.splitlines()
        if " <- " in line
    ]
    return list(dict.fromkeys(end for pair in pairs if len(set(pair)) > 1 for end in pair))


def lineage(workspace: Workspace) -> list[str]:
    match [row.lineage for row in meanings(answer(workspace, "revenue excluding tax", "meaning")) if row.lineage]:
        case [path]:
            return path
        case other:
            raise AssertionError(other)


@pytest.mark.parametrize("state", ["live", "replayed"])
def test_live6_meaning_lineage_is_the_ordered_path(tmp_path: Path, state: str) -> None:
    workspace = fixed(live6(tmp_path)) if state == "replayed" else live6(tmp_path)
    assert lineage(workspace) == PATH


@pytest.mark.parametrize("state", ["live", "replayed"])
def test_live6_meaning_lineage_follows_the_hop_lines(tmp_path: Path, state: str) -> None:
    workspace = fixed(live6(tmp_path)) if state == "replayed" else live6(tmp_path)
    assert lineage(workspace) == hops(workspace)


def test_live6_meaning_lineage_entries_are_table_qualified(tmp_path: Path) -> None:
    path = lineage(live6(tmp_path))
    assert all(any(entry.startswith(f"{table}.") for table in TABLES) for entry in path), path
    assert not [entry for entry in path if entry in TABLES or entry == "Total Excluding Tax"], path
