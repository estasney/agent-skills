from datetime import datetime

import pytest
from fastmcp.exceptions import ToolError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.entities.edit import VerifiedChange, store_change
from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.base import Base
from agent_skills_mcp.atlas.tables.history import Revision
from agent_skills_mcp.atlas.tools import edits as entity_tools
from tests.atlas.conftest import Atlas


def test_two_calls_are_two_revisions_with_rising_numbers(
    atlas: Atlas, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: the entity `orders`.
    Act: give it a description, then an alias.
    Assert: the two calls wrote the last two revisions. Each revision has a time and is closed, and the ids rise by one.
    """
    atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "what a customer buys"})
    atlas("edit_entity", entity=finished["orders"], change={"kind": "add_aliases", "aliases": ["purchases"]})

    entity, alias = Base.metadata.tables["entity"], Base.metadata.tables["alias"]
    revisions = session.scalars(select(Revision).order_by(Revision.id)).all()
    assert [revision.id for revision in revisions] == list(range(1, len(revisions) + 1))
    assert all(isinstance(revision.time, datetime) and revision.open is None for revision in revisions)
    assert [
        session.scalars(select(entity.c.revision_id).where(entity.c.id == finished["orders"])).one(),
        session.scalars(select(alias.c.revision_id).where(alias.c.text == "purchases")).one(),
    ] == [revisions[-2].id, revisions[-1].id]


def test_a_call_that_changes_nothing_makes_no_revision(
    atlas: Atlas, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: the entity `orders` with a new description, which the last revision wrote.
    Act: give it the same description again.
    Assert: the last revision is still the one that wrote the entity, and the history has the entity one time.
    """
    atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "what a customer buys"})

    atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "what a customer buys"})

    entity, earlier = Base.metadata.tables["entity"], Base.metadata.tables["entity_history"]
    written = session.scalars(select(entity.c.revision_id).where(entity.c.id == finished["orders"])).one()
    assert session.scalars(select(func.max(Revision.id))).one() == written
    assert session.scalars(select(earlier.c.ended_by_id).where(earlier.c.id == finished["orders"])).all() == [written]


def test_a_call_that_fails_after_a_change_leaves_no_revision_and_no_history(
    atlas: Atlas, finished: dict[str, str], session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Arrange: the entity `orders` with a new description, and an edit that fails after it wrote the entity.
    Act: give the entity a new label.
    Assert: the call fails. The last revision is still the one of the description, and the history has no new row.
    """

    def fail_after_the_write(session: Session, entity_id: EntityId, change: VerifiedChange) -> None:
        store_change(session, entity_id, change)
        raise RuntimeError("no commit")

    atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "what a customer buys"})
    monkeypatch.setattr(entity_tools, "store_change", fail_after_the_write)

    with pytest.raises(ToolError, match="no commit"):
        atlas("edit_entity", entity=finished["orders"], change={"kind": "relabel", "label": "sales order"})

    entity, earlier = Base.metadata.tables["entity"], Base.metadata.tables["entity_history"]
    of_orders = entity.c.id == finished["orders"]
    assert session.execute(select(entity.c.label, entity.c.revision_id).where(of_orders)).one() == (
        "orders",
        session.scalars(select(func.max(Revision.id))).one(),
    )
    assert session.scalars(select(earlier.c.description).where(earlier.c.id == finished["orders"])).all() == [
        "the orders of the shop"
    ]


def test_marks_and_resolutions_make_no_revision_of_their_own(atlas: Atlas, range_id: str, session: Session) -> None:
    """
    Arrange: an ingested folder with one range at the mark stage.
    Act: mark a name, create an entity with that name as its label, and resolve the mention to the entity.
    Assert: the database has one revision, and it wrote the entity.
    """
    atlas("mark_range", marks={"range": range_id, "directives": ["text=SalesOrderHeader"], "complete": True})
    [header] = atlas("create_entities", entities=[{"label": "SalesOrderHeader", "description": "a table"}])[
        "entities_created"
    ]
    atlas("resolve_mentions", range=range_id, resolutions=[{"mention": "M1", "entity": header["id"]}])

    entity = Base.metadata.tables["entity"]
    assert session.scalars(select(Revision.id)).all() == [1]
    assert session.scalars(select(entity.c.revision_id)).all() == [1]
