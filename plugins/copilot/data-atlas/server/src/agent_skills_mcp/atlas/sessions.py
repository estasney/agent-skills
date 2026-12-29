import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from functools import cache

from sqlalchemy import Engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.atlas.names import split_trigrams_as_json
from agent_skills_mcp.atlas.settings import get_settings


def add_trigger_functions(connection: sqlite3.Connection, record: ConnectionPoolEntry) -> None:
    """Give a new connection of the engine the function that the triggers of the database call."""
    connection.create_function("split_trigrams", 1, split_trigrams_as_json, deterministic=True)


@cache
def get_engine() -> Engine:
    """The one engine of the process, on the database of its settings."""
    engine = get_settings().get_engine()
    event.listen(engine, "connect", add_trigger_functions)
    # The connection that ran the migrations is older than the listener. Each connection after this has the function.
    engine.dispose()
    return engine


@cache
def get_sessionmaker() -> sessionmaker[Session]:
    """The sessions of the process, on its one engine."""
    return sessionmaker(get_engine())


@contextmanager
def open_session() -> Generator[Session]:
    """A session that closes without a commit."""
    with get_sessionmaker()() as session:
        yield session
