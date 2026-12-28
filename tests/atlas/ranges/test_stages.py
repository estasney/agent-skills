import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_commit_fails_when_a_mention_has_no_resolution(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with three mentions, one of them resolved.
    Act: commit.
    Assert: the call fails, the error names the two unresolved mentions, and the range stays at the resolve stage.
    """
    atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader", "text=customer_account", "text=joins"])
    atlas("commit", range=range_id)
    create = {"kind": "create", "mention": "M1", "label": "header", "description": "a table"}
    resolved = atlas("resolve", range=range_id, resolutions=[create])

    with pytest.raises(ToolError) as refused:
        atlas("commit", range=range_id)

    assert resolved["unresolved"] == ["M2", "M3"]
    assert str(refused.value) == f"{range_id} has no resolution for M2, M3. It stays at stage resolve"
    assert atlas("list_ranges") == {"unmarked": [], "unresolved": [range_id], "done": 0}


def test_a_commit_closes_each_stage_when_every_mention_has_a_resolution(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the mark stage with one marked name.
    Act: commit, resolve the mention, and commit again.
    Assert: the first reply has the resolve stage and the second reply has the done stage.
    """
    atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader"])

    marked = atlas("commit", range=range_id)
    create = {"kind": "create", "mention": "M1", "label": "header", "description": "a table"}
    atlas("resolve", range=range_id, resolutions=[create])
    resolved = atlas("commit", range=range_id)

    assert marked == {"range": range_id, "stage": "resolve"}
    assert resolved == {"range": range_id, "stage": "done"}


def test_a_finished_range_is_done(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a range with every mention resolved and both stages committed.
    Act: list the ranges and commit the range again.
    Assert: the range is done, no range has work, and the commit is refused with the id and the stage of the range.
    """
    assert atlas("list_ranges") == {"unmarked": [], "unresolved": [], "done": 1}
    with pytest.raises(ToolError) as refused:
        atlas("commit", range="R1")

    assert str(refused.value) == "R1 is at stage done. It has no stage to close"
