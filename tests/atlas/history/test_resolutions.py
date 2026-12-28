from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.tables.base import Base
from agent_skills_mcp.atlas.tables.history import Revision
from tests.atlas.conftest import Atlas


def test_a_revised_resolution_that_adds_an_alias_makes_a_revision_for_the_alias(
    atlas: Atlas, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: a finished range where `customer account` and `customer_account` are two entities. It has one revision.
    Act: revise the mention of `customer account` to the other entity.
    Assert: the call made the second revision, which wrote the new alias of the other entity.
    """
    [place] = atlas("get_mentions", entities=[finished["customer account"]])["result"]

    atlas(
        "revise", resolutions=[{"kind": "match", "mention": place["mention"], "entity": finished["customer_account"]}]
    )

    alias = Base.metadata.tables["alias"]
    assert session.scalars(select(Revision.id)).all() == [1, 2]
    assert session.execute(select(alias.c.entity_id, alias.c.text, alias.c.revision_id)).all() == [
        (finished["customer_account"], "customer account", 2)
    ]


def test_a_revised_resolution_that_adds_no_alias_makes_no_revision(
    atlas: Atlas, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: a finished range where the mention of `customer account` is revised to the entity `customer_account`.
    Act: revise the mention to the entity `customer account` again, which has the quote as its label.
    Assert: the mention has the new resolution, and the database has no third revision.
    """
    [place] = atlas("get_mentions", entities=[finished["customer account"]])["result"]
    atlas(
        "revise", resolutions=[{"kind": "match", "mention": place["mention"], "entity": finished["customer_account"]}]
    )

    atlas(
        "revise", resolutions=[{"kind": "match", "mention": place["mention"], "entity": finished["customer account"]}]
    )

    assert atlas("get_mentions", entities=[finished["customer account"]])["result"] == [place]
    assert session.scalars(select(Revision.id)).all() == [1, 2]
