import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.tables.base import Base
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.history import Revision
from tests.atlas.conftest import Atlas


def test_an_update_that_sets_the_values_that_a_row_has_makes_no_revision(
    finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: four entities.
    Act: update each entity to the label that it has, and commit.
    Assert: the database has no new revision.
    """
    before = session.scalars(select(func.max(Revision.id))).one()

    session.execute(update(Entity).values(label=Entity.label))
    session.commit()

    assert session.scalars(select(func.max(Revision.id))).one() == before


def test_a_commit_that_changed_nothing_passes_after_another_call_wrote(
    atlas: Atlas, finished: dict[str, str], session: Session
) -> None:
    """
    Arrange: a session that read an entity, and a call that changed the entity after that.
    Act: commit the session, which changed nothing.
    Assert: the commit passes, because it writes no revision. The last revision is the one of the call.
    """
    entity = Base.metadata.tables["entity"]
    session.get_one(Entity, finished["orders"])
    atlas("edit_entity", entity=finished["orders"], change={"kind": "describe", "description": "what a customer buys"})

    session.commit()

    assert (
        session.scalars(select(func.max(Revision.id))).one()
        == session.scalars(select(entity.c.revision_id).where(entity.c.id == finished["orders"])).one()
    )


def test_a_commit_that_leaves_a_revision_open_is_refused(data_dir: Path, finished: dict[str, str]) -> None:
    """
    Arrange: a connection of another program, which checks foreign keys and does not close a revision.
    Act: change a description and commit.
    Assert: the database refuses the commit.
    """
    database = sqlite3.connect(data_dir / "data-atlas.sqlite3")
    database.execute("PRAGMA foreign_keys=ON")
    database.execute("UPDATE entity SET description = 'what a customer buys' WHERE label = 'orders'")

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY constraint failed"):
        database.commit()

    database.close()
