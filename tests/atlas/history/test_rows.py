from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.tables.base import Base
from agent_skills_mcp.atlas.tables.history import Revision
from tests.atlas.conftest import Atlas


def test_an_edit_of_a_description_and_of_a_label_keeps_each_earlier_row(
    atlas: Atlas, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: the entity `orders`.
    Act: give it a description, then the label `sales order`.
    Assert: the history has the row before each edit, and each row ends at the revision where the next one begins.
    """
    atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "what a customer buys"})
    atlas("edit_entity", entity=finished["orders"], change={"kind": "relabel", "label": "sales order"})

    entity, earlier = Base.metadata.tables["entity"], Base.metadata.tables["entity_history"]
    rows = session.execute(
        select(earlier).where(earlier.c.id == finished["orders"]).order_by(earlier.c.revision_id)
    ).all()
    now = session.execute(select(entity).where(entity.c.id == finished["orders"])).one()
    assert [(row.label, row.description) for row in rows] == [
        ("orders", "the orders of the shop"),
        ("orders", "what a customer buys"),
    ]
    assert [row.ended_by_id for row in rows] == [rows[1].revision_id, now.revision_id]


def test_a_new_alias_and_a_new_link_have_the_revision_of_their_call(
    atlas: Atlas, folder: Path, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: the entity `orders`, and a file in the inventory.
    Act: add an alias to the entity, then link the file to it.
    Assert: the alias has the revision of the first call, and the link has the revision of the second.
    """
    path = str(folder / "docs" / "orders.md")

    atlas("edit_entity", entity=finished["orders"], change={"kind": "add_aliases", "aliases": ["purchases"]})
    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [path]})

    alias, link = Base.metadata.tables["alias"], Base.metadata.tables["file_link"]
    last_two = session.scalars(select(Revision.id).order_by(Revision.id.desc()).limit(2)).all()
    assert session.scalars(select(alias.c.revision_id).where(alias.c.text == "purchases")).all() == [last_two[1]]
    assert session.execute(select(link.c.entity_id, link.c.revision_id)).all() == [(finished["orders"], last_two[0])]


def test_a_merge_is_one_revision_and_keeps_each_earlier_row(
    atlas: Atlas, folder: Path, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: two entities. The one with the higher id has a linked file and then the alias `client`.
    Act: merge the two entities.
    Assert: the history has the entity, its link and its alias as they were, and one revision ended them all.
    """
    kept, other = finished["customer_account"], finished["customer account"]
    path = str(folder / "docs" / "orders.md")
    atlas("edit_entity", entity=other, change={"kind": "link_files", "files": [path]})
    atlas("edit_entity", entity=other, change={"kind": "add_aliases", "aliases": ["client"]})

    atlas("merge_entities", entities=[kept, other])

    tables = Base.metadata.tables
    merge = session.scalars(select(func.max(Revision.id))).one()
    entity, link, alias = (tables[f"{name}_history"] for name in ("entity", "file_link", "alias"))
    assert session.execute(select(entity.c.id, entity.c.merged_into_id).where(entity.c.ended_by_id == merge)).all() == [
        (other, None)
    ]
    assert session.scalars(select(link.c.entity_id).where(link.c.ended_by_id == merge)).all() == [other]
    assert session.execute(
        select(alias.c.entity_id, alias.c.text, alias.c.revision_id).where(alias.c.ended_by_id == merge)
    ).all() == [(other, "client", merge - 1)]
