"""Runs only from `db.upgrade`, which passes the connection of its transaction."""

from alembic import context
from sqlalchemy import Connection, text

from agent_skills_mcp.atlas.orm import Base


def run_migrations_online() -> None:
    match context.config.attributes.get("connection"):
        case Connection() as connection:
            pass
        case _:
            raise RuntimeError("no connection in the Alembic config; run migrations through db.upgrade")
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
        violations = connection.execute(text("PRAGMA foreign_key_check")).all()
        if violations:
            raise RuntimeError(f"foreign_key_check failed after migration: {[tuple(row) for row in violations]}")


run_migrations_online()
