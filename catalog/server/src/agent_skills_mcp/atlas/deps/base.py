from fastmcp.dependencies import Depends

from agent_skills_mcp.atlas.sessions import get_engine, open_session
from agent_skills_mcp.atlas.settings import get_settings

GetSettingsDep = Depends(get_settings)

GetEngineDep = Depends(get_engine)

SessionDep = Depends(open_session)
