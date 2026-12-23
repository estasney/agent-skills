from collections.abc import AsyncGenerator, Callable
from datetime import datetime

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan
from sqlalchemy import Engine

from agent_skills_mcp.atlas.db import get_atlas_engine
from agent_skills_mcp.atlas.settings import RangeSearchSettings


def build_atlas_lifespan(
    read_settings: Callable[[], RangeSearchSettings], read_time: Callable[[], datetime]
) -> Lifespan:
    @lifespan
    async def provide_context(server: object) -> AsyncGenerator[dict[str, object]]:
        yield {"read_settings": read_settings, "read_time": read_time}

    return provide_context


def read_call_settings() -> RangeSearchSettings:
    return get_context().lifespan_context["read_settings"]()


def find_read_time() -> Callable[[], datetime]:
    return get_context().lifespan_context["read_time"]


CallSettings = Depends(read_call_settings)
ReadTime = Depends(find_read_time)


def get_writing_engine(settings: RangeSearchSettings = CallSettings) -> Engine:
    return get_atlas_engine(settings)


def get_reading_engine(settings: RangeSearchSettings = CallSettings) -> Engine:
    return get_atlas_engine(settings).execution_options(begin="BEGIN")


WritingEngine = Depends(get_writing_engine)
ReadingEngine = Depends(get_reading_engine)
