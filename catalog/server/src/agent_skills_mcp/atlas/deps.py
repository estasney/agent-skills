import asyncio
from asyncio import Lock
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from sqlalchemy.orm import Session, sessionmaker
from uncalled_for import without_dependencies

from agent_skills_mcp.atlas.settings import Settings, get_settings

GetSettingsDep = Depends(get_settings)

# A tool takes its session from what the lifespan of `build_atlas_server` made.


@asynccontextmanager
async def open_tool_session() -> AsyncGenerator[Session]:
    """
    One session for the call. It closes without a commit, so a tool that writes commits.
    The lock of the server is held for the call, so the tools run one after the other.
    """
    made = get_context().lifespan_context
    lock: Lock = made["lock"]
    make_session: sessionmaker[Session] = made["sessionmaker"]
    async with lock:
        with make_session() as session:
            yield session


ToolSessionDep = Depends(open_tool_session)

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
