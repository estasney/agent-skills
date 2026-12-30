from collections.abc import Generator
from contextlib import contextmanager

from fastmcp.dependencies import Depends
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from agent_skills_mcp.atlas.settings import get_engine, get_settings

GetSettingsDep = Depends(get_settings)

GetEngineDep = Depends(get_engine)


def get_session_maker(engine: Engine = GetEngineDep) -> sessionmaker[Session]:
    return sessionmaker(engine)


GetSessionMakerDep = Depends(get_session_maker)


@contextmanager
def open_session(session_maker: sessionmaker[Session] = GetSessionMakerDep) -> Generator[Session]:
    """It closes without a commit."""
    with session_maker() as session:
        yield session


SessionDep = Depends(open_session)
