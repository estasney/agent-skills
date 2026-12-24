import asyncio
from collections.abc import AsyncGenerator, Callable
from pathlib import Path

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_context
from fastmcp.server.lifespan import Lifespan, lifespan
from sqlalchemy import Engine

from agent_skills_mcp.atlas.database.starting import start_database
from agent_skills_mcp.atlas.settings import RangeSearchSettings, load_settings
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.errors import BadSettings
from agent_skills_mcp.user_settings.find import find_atlas_database, find_user_settings


def require_user_settings(settings: ServerSettings) -> UserSettings:
    try:
        return find_user_settings(settings)
    except (OSError, BadSettings) as error:
        raise ToolError(
            f"Data Atlas has no settings to run with. {error}\nCorrect the file with update_settings, then call again."
        ) from error


def read_atlas_settings(settings: ServerSettings) -> RangeSearchSettings:
    user_settings = require_user_settings(settings)
    return load_settings(
        RangeSearchSettings,
        database=find_atlas_database(settings, user_settings),
        range_max=user_settings.atlas_range_max,
        lease_seconds=user_settings.atlas_lease_seconds,
        trigram_threshold=user_settings.atlas_trigram_threshold,
    )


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
