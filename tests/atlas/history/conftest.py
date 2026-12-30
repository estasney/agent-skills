from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.settings import get_engine, migrate_database


@pytest.fixture
def session(data_dir: Path) -> Iterator[Session]:
    """A session on the migrated database of the test. A test reads with it what the tools stored."""
    migrate_database(get_engine())
    with Session(get_engine()) as session:
        yield session
