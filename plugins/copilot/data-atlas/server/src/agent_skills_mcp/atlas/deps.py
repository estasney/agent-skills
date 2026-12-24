from collections.abc import AsyncGenerator

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan
from sqlalchemy import Engine

from agent_skills_mcp.atlas.settings import Settings


def build_atlas_lifespan(settings: Settings) -> Lifespan:
    @lifespan
    async def provide_context(server: object) -> AsyncGenerator[dict[str, object]]:
        engine = settings.engine
        yield {"settings": settings, "engine": engine}
        engine.dispose()

    return provide_context


def get_settings() -> Settings:
    return get_context().lifespan_context["settings"]


def get_engine() -> Engine:
    return get_context().lifespan_context["engine"]


GetSettingsDep = Depends(get_settings)
GetEngineDep = Depends(get_engine)
