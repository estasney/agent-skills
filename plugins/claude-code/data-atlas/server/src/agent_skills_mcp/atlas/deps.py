import asyncio
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from sqlalchemy.orm import Session, sessionmaker
from uncalled_for import without_dependencies

from agent_skills_mcp.atlas.settings import Settings, build_settings
from agent_skills_mcp.settings import ServerSettings

# A tool takes what the lifespan of `build_atlas_server` made.


def get_settings() -> Settings:
    return get_context().lifespan_context["settings"]


def get_sessions() -> sessionmaker[Session]:
    return get_context().lifespan_context["sessions"]


@asynccontextmanager
async def borrow_write_sessions() -> AsyncGenerator[sessionmaker[Session]]:
    """Hold the write lock of the server for the call, so the tools that write run one after the other."""
    async with get_context().lifespan_context["write_lock"]:
        yield get_sessions()


GetSettingsDep = Depends(get_settings)
GetSessionsDep = Depends(get_sessions)
GetWriteSessionsDep = Depends(borrow_write_sessions)

# A command has no server. It takes the same values, made from the settings that the server would read.


def read_settings() -> Settings:
    return build_settings(ServerSettings())


ReadSettingsDep = Depends(read_settings)


@contextmanager
def open_session(settings: Settings = ReadSettingsDep) -> Generator[Session]:
    engine = settings.get_engine()
    with Session(engine) as session:
        yield session
    engine.dispose()


OpenSessionDep = Depends(open_session)


def run_command(command: Callable[..., None]) -> None:
    """Call a function that is not a tool with its dependencies resolved, as the server does for a tool."""
    asyncio.run(without_dependencies(command)())
