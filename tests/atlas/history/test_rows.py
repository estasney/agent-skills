from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.tables.base import Base
from agent_skills_mcp.atlas.tables.history import Revision
from tests.atlas.conftest import Atlas


def test_a_revised_decision_keeps_the_earlier_decision(
    atlas: Atlas, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: a finished range where `customer account` and `customer_account` are two entities.
    Act: revise the item of `customer account` to the other entity.
    Assert: the history has the item with no entity and with its first entity, and the revise ended the second row.
    """
    [mention] = atlas("get_mentions", entities=[finished["customer account"]])["result"]

    atlas("revise", decisions=[{"kind": "match", "item": mention["item"], "entity": finished["customer_account"]}])

    item, earlier = Base.metadata.tables["item"], Base.metadata.tables["item_history"]
    of_item = earlier.c.id == str(mention["item"])
    assert session.scalars(select(earlier.c.entity_id).where(of_item).order_by(earlier.c.revision_id)).all() == [
        None,
        finished["customer account"],
    ]
    assert session.execute(
        select(item.c.entity_id, item.c.revision_id).where(item.c.id == str(mention["item"]))
    ).one() == (
        finished["customer_account"],
        session.scalars(select(func.max(earlier.c.ended_by_id)).where(of_item)).one(),
    )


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


def test_a_new_alias_and_a_linked_file_have_the_revision_of_their_call(
    atlas: Atlas, folder: Path, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: the entity `orders`, and a file in the inventory.
    Act: add an alias to the entity, then link the file to it.
    Assert: the alias has the revision of the first call. The history has the file without an entity until the second.
    """
    path = str(folder / "docs" / "orders.md")

    atlas("edit_entity", entity=finished["orders"], change={"kind": "add_aliases", "aliases": ["purchases"]})
    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [path]})

    alias, earlier = Base.metadata.tables["alias"], Base.metadata.tables["file_history"]
    last_two = session.scalars(select(Revision.id).order_by(Revision.id.desc()).limit(2)).all()
    assert session.scalars(select(alias.c.revision_id).where(alias.c.text == "purchases")).all() == [last_two[1]]
    assert session.execute(select(earlier.c.path, earlier.c.entity_id, earlier.c.ended_by_id)).all() == [
        (path, None, last_two[0])
    ]


def test_a_merge_is_one_revision_and_keeps_each_earlier_row(
    atlas: Atlas, folder: Path, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: two entities. The one with the higher id has a mention, a linked file and then the alias `client`.
    Act: merge the two entities.
    Assert: the history has the entity, its item, its file and its alias as they were, and one revision ended them all.
    """
    kept, other = finished["customer_account"], finished["customer account"]
    path = str(folder / "docs" / "orders.md")
    atlas("edit_entity", entity=other, change={"kind": "link_files", "files": [path]})
    atlas("edit_entity", entity=other, change={"kind": "add_aliases", "aliases": ["client"]})

    atlas("merge_entities", entities=[kept, other])

    tables = Base.metadata.tables
    merge = session.scalars(select(func.max(Revision.id))).one()
    entity, item, file, alias = (tables[f"{name}_history"] for name in ("entity", "item", "file", "alias"))
    assert session.execute(select(entity.c.id, entity.c.merged_into_id).where(entity.c.ended_by_id == merge)).all() == [
        (other, None)
    ]
    assert session.scalars(select(item.c.entity_id).where(item.c.ended_by_id == merge)).all() == [other]
    assert session.execute(select(file.c.path, file.c.entity_id).where(file.c.ended_by_id == merge)).all() == [
        (path, other)
    ]
    assert session.execute(
        select(alias.c.entity_id, alias.c.text, alias.c.revision_id).where(alias.c.ended_by_id == merge)
    ).all() == [(other, "client", merge - 1)]
