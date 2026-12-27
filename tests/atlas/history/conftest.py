from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.sessions import open_session


@pytest.fixture
def session(data_dir: Path) -> Iterator[Session]:
    """A session on the database of the test. A test reads with it what the tools stored."""
    with open_session() as session:
        yield session
