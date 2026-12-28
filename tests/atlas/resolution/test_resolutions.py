import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_resolution_with_an_unknown_mention_or_entity_fails_and_writes_nothing(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one mention.
    Act: resolve the mention and a mention that is not there, then match an entity that is not there.
    Assert: both calls fail and the mention is still unresolved.
    """
    atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)
    create = {"kind": "create", "mention": "M1", "label": "header", "description": "a table"}

    with pytest.raises(ToolError, match="M9 is not a mention of this range"):
        atlas("resolve", range=range_id, resolutions=[create, {**create, "mention": "M9", "label": "detail"}])
    with pytest.raises(ToolError, match="Q99 is not an entity"):
        atlas("resolve", range=range_id, resolutions=[{"kind": "match", "mention": "M1", "entity": "Q99"}])

    assert atlas("search_entities", search="header")["result"] == []


def test_a_revise_changes_the_resolution_of_a_finished_mention(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a finished range where `customer account` and `customer_account` are two entities.
    Act: revise the mention of `customer account` to the other entity.
    Assert: the other entity has both mentions and the name as an alias.
    """
    [place] = atlas("get_mentions", entities=[finished["customer account"]])["result"]

    match = {"kind": "match", "mention": place["mention"], "entity": finished["customer_account"]}

    revised = atlas("revise", resolutions=[match])["result"]

    assert revised == [{"mention": place["mention"], "entity": finished["customer_account"]}]
    assert [each["quote"] for each in atlas("get_mentions", entities=[finished["customer_account"]])["result"]] == [
        "customer_account",
        "customer account",
    ]
    assert atlas("get_entities", entities=[finished["customer_account"]])["result"][0]["aliases"] == [
        "customer account"
    ]


def test_a_revise_of_an_unfinished_mention_fails(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one mention.
    Act: revise the mention.
    Assert: the call fails.
    """
    atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)
    create = {"kind": "create", "mention": "M1", "label": "header", "description": "a table"}

    with pytest.raises(ToolError, match="M1 is not a mention of a finished range"):
        atlas("revise", resolutions=[create])
