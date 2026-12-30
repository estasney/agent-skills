import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


@pytest.fixture
def header(atlas: Atlas, range_id: str) -> str:
    """The Q id of the entity `header`. The range is at the resolve stage with the mention M1 of `SalesOrderHeader`."""
    atlas("mark_range", marks={"range": range_id, "directives": ["text=SalesOrderHeader"], "complete": True})
    [created] = atlas("create_entities", entities=[{"label": "header", "description": "a table"}])["entities_created"]
    return str(created["id"])


def test_a_resolved_mention_makes_its_exact_text_an_alias_of_the_entity(
    atlas: Atlas, range_id: str, header: str
) -> None:
    """
    Arrange: a range at the resolve stage with one mention, and an entity with another label.
    Act: resolve the mention to the entity.
    Assert: the entity has the exact text as an alias, and a search by that text finds the entity.
    """
    atlas("resolve_mentions", resolutions=[{"mention": "M1", "entity": header}])

    [found] = atlas("get_entities", entities=[header])["result"]
    assert found["aliases"] == ["SalesOrderHeader"]
    assert [hit["id"] for hit in atlas("search_entities", search="salesorderheader")["result"]] == [header]


def test_a_resolution_with_an_unknown_mention_or_entity_fails_and_writes_nothing(
    atlas: Atlas, range_id: str, header: str
) -> None:
    """
    Arrange: a range at the resolve stage with one mention, and one entity.
    Act: resolve the mention and a mention that is not there, then resolve the mention to an entity that is not there.
    Assert: both calls fail and the mention is still unresolved.
    """
    resolution = {"mention": "M1", "entity": header}

    with pytest.raises(ToolError, match=r"^M9 is not a mention of a range with complete marks$"):
        atlas("resolve_mentions", resolutions=[resolution, {**resolution, "mention": "M9"}])
    with pytest.raises(ToolError, match=r"^Q99 is not an entity$"):
        atlas("resolve_mentions", resolutions=[{"mention": "M1", "entity": "Q99"}])

    assert [mention["id"] for mention in atlas("list_unresolved_mentions", range=range_id)["result"]] == ["M1"]


def test_a_resolution_to_a_merged_id_gives_the_mention_the_kept_entity(
    atlas: Atlas, range_id: str, header: str
) -> None:
    """
    Arrange: a range at the resolve stage with one mention, and the entity `header` merged into a lower id.
    Act: resolve the mention to the merged id.
    Assert: the kept entity has the mention.
    """
    [later] = atlas("create_entities", entities=[{"label": "order header", "description": "a table"}])[
        "entities_created"
    ]
    atlas("merge_entities", entities=[header, later["id"]])

    atlas("resolve_mentions", resolutions=[{"mention": "M1", "entity": later["id"]}])

    assert [place["entity"] for place in atlas("get_mentions", entities=[header])["result"]] == [header]


def test_a_resolution_of_a_mention_of_a_done_range_corrects_it(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a range that is done, where `customer account` and `customer_account` are two entities.
    Act: resolve the mention of `customer account` to the other entity.
    Assert: the reply lists no unresolved mention, and the other entity has both mentions and the name as an alias.
    """
    [place] = atlas("get_mentions", entities=[finished["customer account"]])["result"]

    revised = atlas(
        "resolve_mentions", resolutions=[{"mention": place["mention"], "entity": finished["customer_account"]}]
    )

    assert revised == {"unresolved_mentions": []}
    assert [each["quote"] for each in atlas("get_mentions", entities=[finished["customer_account"]])["result"]] == [
        "customer_account",
        "customer account",
    ]
    assert atlas("get_entities", entities=[finished["customer_account"]])["result"][0]["aliases"] == [
        "customer account"
    ]


def test_a_mention_of_a_range_whose_marks_are_not_complete_takes_no_resolution(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the mark stage with one mark, and one entity.
    Act: resolve the mention.
    Assert: the call fails and names the mention.
    """
    atlas("mark_range", marks={"range": range_id, "directives": ["text=SalesOrderHeader"], "complete": False})
    [entity] = atlas("create_entities", entities=[{"label": "header", "description": "a table"}])["entities_created"]

    with pytest.raises(ToolError, match=r"^M1 is not a mention of a range with complete marks$"):
        atlas("resolve_mentions", resolutions=[{"mention": "M1", "entity": entity["id"]}])
