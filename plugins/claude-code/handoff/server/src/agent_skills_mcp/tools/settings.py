from typing import Annotated, Literal

from fastmcp.server.context import Context
from fastmcp.tools import ToolResult
from pydantic import Field, ValidationError

from agent_skills_mcp.deps import GetServerSettingsDep
from agent_skills_mcp.models.settings import SettingsReport
from agent_skills_mcp.settings import ServerSettings, save_user_settings
from agent_skills_mcp.text_tools import plain_tool, record_tool
from agent_skills_mcp.vexicon import vexicon_paths


def settings_report(settings: ServerSettings) -> SettingsReport:
    user = settings.current_user_settings()
    return SettingsReport(
        settings_file=None if settings.user_settings is not None else str(settings.settings_file),
        data_dir=str(settings.data_dir),
        settings=user,
        vexicon=vexicon_paths(settings),
        atlas_database=str(settings.find_atlas_database(user)),
    )


@record_tool
async def get_settings(
    ctx: Context,
    settings: ServerSettings = GetServerSettingsDep,
) -> SettingsReport:
    """Return the user's agent-skills settings, the file that holds them, the vexicon paths and the Data Atlas database."""
    return settings_report(settings)


@plain_tool
async def update_settings(
    ctx: Context,
    *,
    lessons_space: str | None = None,
    embedding_repo_id: Annotated[str | None, Field(description="A space keeps the model it was created with.")] = None,
    device: Literal["auto", "cpu", "cuda"] | None = None,
    vexicon: bool | None = None,
    atlas_database: str | None = None,
    atlas_range_max: int | None = None,
    atlas_lease_seconds: int | None = None,
    atlas_trigram_threshold: float | None = None,
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """Change the user's agent-skills settings. Only the settings you pass change. Use only when the user asks."""
    changes = {
        key: value
        for key, value in {
            "lessons_space": lessons_space,
            "embedding_repo_id": embedding_repo_id,
            "device": device,
            "vexicon": vexicon,
            "atlas_database": atlas_database,
            "atlas_range_max": atlas_range_max,
            "atlas_lease_seconds": atlas_lease_seconds,
            "atlas_trigram_threshold": atlas_trigram_threshold,
        }.items()
        if value is not None
    }
    if not changes:
        return ToolResult(content="No setting given. Nothing changed.", is_error=True)
    try:
        save_user_settings(settings.settings_file, changes)
    except (OSError, ValidationError) as error:
        return ToolResult(content=f"Could not save the settings: {error}", is_error=True)
    names = ", ".join(changes)
    return ToolResult(content=f"Saved {names} to {settings.settings_file}")


SETTINGS_TOOLS = [get_settings]
SETTINGS_FILE_TOOLS = [update_settings]
