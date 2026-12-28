from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.tables.base import Base
from agent_skills_mcp.atlas.tables.history import Revision
from tests.atlas.conftest import Atlas


def test_a_link_and_an_unlink_of_a_file_keep_the_earlier_link(
    atlas: Atlas, folder: Path, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: the entity `orders`, and a file in the inventory.
    Act: link the file to the entity, then unlink it.
    Assert: the file has no link. The history has the link of the first call, and the second call ended it.
    """
    path = str(folder / "docs" / "orders.md")

    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [path]})
    atlas("edit_entity", entity=finished["orders"], change={"kind": "unlink_files", "files": [path]})

    link, earlier = Base.metadata.tables["file_link"], Base.metadata.tables["file_link_history"]
    unlinked, linked = session.scalars(select(Revision.id).order_by(Revision.id.desc()).limit(2)).all()
    assert session.execute(select(link)).all() == []
    assert session.execute(select(earlier.c.entity_id, earlier.c.revision_id, earlier.c.ended_by_id)).all() == [
        (finished["orders"], linked, unlinked)
    ]


def test_a_merge_that_moves_files_keeps_each_earlier_link(
    atlas: Atlas, folder: Path, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: two files in the inventory, both linked to the entity with the higher id of two.
    Act: merge the two entities.
    Assert: the merge wrote the link of each file to the kept entity, and the history has each link to the other entity.
    """
    kept, other = finished["customer_account"], finished["customer account"]
    (folder / "docs" / "accounts.md").write_text("Each account has an owner.\n")
    atlas("ingest_location", root_folder=str(folder))
    paths = [str(folder / "docs" / name) for name in ("accounts.md", "orders.md")]
    atlas("edit_entity", entity=other, change={"kind": "link_files", "files": paths})

    atlas("merge_entities", entities=[kept, other])

    link, earlier = Base.metadata.tables["file_link"], Base.metadata.tables["file_link_history"]
    merge = session.scalars(select(func.max(Revision.id))).one()
    assert session.execute(select(link.c.entity_id, link.c.revision_id)).all() == [(kept, merge)] * 2
    assert (
        session.execute(select(earlier.c.entity_id, earlier.c.revision_id, earlier.c.ended_by_id)).all()
        == [(other, merge - 1, merge)] * 2
    )
