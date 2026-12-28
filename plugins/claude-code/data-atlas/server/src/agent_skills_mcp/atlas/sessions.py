from collections.abc import Generator
from contextlib import contextmanager
from functools import cache

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from agent_skills_mcp.atlas.settings import get_settings


@cache
def get_engine() -> Engine:
    """The one engine of the process, on the database of its settings."""
    return get_settings().get_engine()


@cache
def get_sessionmaker() -> sessionmaker[Session]:
    """The sessions of the process, on its one engine."""
    return sessionmaker(get_engine())


@contextmanager
def open_session() -> Generator[Session]:
    """A session that closes without a commit."""
    with get_sessionmaker()() as session:
        yield session
