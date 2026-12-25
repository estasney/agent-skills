import asyncio
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from sqlalchemy.orm import Session, sessionmaker
from uncalled_for import without_dependencies

from agent_skills_mcp.atlas.settings import Settings, get_settings

GetSettingsDep = Depends(get_settings)

# A tool that reads or writes the database takes what the lifespan of `build_atlas_server` made.


def get_sessionmaker() -> sessionmaker[Session]:
    return get_context().lifespan_context["sessionmaker"]


@asynccontextmanager
async def borrow_write_sessionmaker() -> AsyncGenerator[sessionmaker[Session]]:
    """Hold the write lock of the server for the call, so the tools that write run one after the other."""
    async with get_context().lifespan_context["write_lock"]:
        yield get_sessionmaker()


GetSessionmakerDep = Depends(get_sessionmaker)
GetWriteSessionmakerDep = Depends(borrow_write_sessionmaker)

# A command has no server, so it opens its own session.


@contextmanager
def open_command_session(settings: Settings = GetSettingsDep) -> Generator[Session]:
    engine = settings.get_engine()
    with Session(engine) as session:
        yield session
    engine.dispose()


OpenCommandSessionDep = Depends(open_command_session)


def run_command(command: Callable[..., None]) -> None:
    """Call a function that is not a tool with its dependencies resolved, as the server does for a tool."""
    asyncio.run(without_dependencies(command)())
