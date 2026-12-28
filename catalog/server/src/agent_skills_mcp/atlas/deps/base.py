import asyncio
from collections.abc import Callable

from fastmcp.dependencies import Depends
from uncalled_for import without_dependencies

from agent_skills_mcp.atlas.sessions import get_engine, open_session
from agent_skills_mcp.atlas.settings import get_settings

GetSettingsDep = Depends(get_settings)

GetEngineDep = Depends(get_engine)

SessionDep = Depends(open_session)


def run_command(command: Callable[..., None]) -> None:
    """Call a function that is not a tool with its dependencies resolved, as the server does for a tool."""
    asyncio.run(without_dependencies(command)())
