import asyncio
from collections.abc import AsyncGenerator, Callable
from pathlib import Path

from fastmcp.dependencies import Depends
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan
from sqlalchemy import Engine

from agent_skills_mcp.atlas.settings import RangeSearchSettings
from agent_skills_mcp.atlas.starting import start_database


def build_atlas_lifespan(read_settings: Callable[[], RangeSearchSettings], data_folder: Path) -> Lifespan:
    @lifespan
    async def provide_context(server: object) -> AsyncGenerator[dict[str, object]]:
        await asyncio.to_thread(start_database, read_settings, data_folder)
        yield {"read_settings": read_settings}

    return provide_context


def read_call_settings() -> RangeSearchSettings:
    return get_context().lifespan_context["read_settings"]()


CallSettings = Depends(read_call_settings)


async def get_writing_engine(settings: RangeSearchSettings = CallSettings) -> Engine:
    return await asyncio.to_thread(settings.get_engine)


WritingEngine = Depends(get_writing_engine)


def get_reading_engine(engine: Engine = WritingEngine) -> Engine:
    return engine.execution_options(begin="BEGIN")


ReadingEngine = Depends(get_reading_engine)
