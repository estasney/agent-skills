from collections.abc import Generator
from contextlib import contextmanager

from fastmcp.dependencies import Depends
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.settings import get_engine, get_settings


@contextmanager
def open_session() -> Generator[Session]:
    """It closes without a commit."""
    with Session(get_engine()) as session:
        yield session


GetSettingsDep = Depends(get_settings)

GetEngineDep = Depends(get_engine)

SessionDep = Depends(open_session)
