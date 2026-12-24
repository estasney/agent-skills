from collections.abc import AsyncGenerator

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan
from sqlalchemy import Engine

from agent_skills_mcp.atlas.settings import Settings


def build_atlas_lifespan(settings: Settings) -> Lifespan:
    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        engine = settings.get_engine()
        yield {"settings": settings}
        engine.dispose()

    return run


def get_settings() -> Settings:
    return get_context().lifespan_context["settings"]


def get_engine() -> Engine:
    return get_settings().get_engine()


GetSettingsDep = Depends(get_settings)
GetEngineDep = Depends(get_engine)
