from typing import Annotated, Literal

from fastmcp.server.context import Context
from fastmcp.tools import ToolResult
from pydantic import Field, ValidationError

from agent_skills_mcp.atlas.proxy import atlas_database
from agent_skills_mcp.deps import GetServerSettingsDep
from agent_skills_mcp.models.settings import SettingsReport, UsedSettings, UserSettings
from agent_skills_mcp.settings import ServerSettings, ToolGroup, save_user_settings
from agent_skills_mcp.text_tools import plain_tool, record_tool
from agent_skills_mcp.vexicon import vexicon_paths


def setting_group(name: str) -> ToolGroup:
    match name:
        case "atlas_database":
            return ToolGroup.atlas
        case _:
            return ToolGroup.vexicon


def used_settings(settings: ServerSettings) -> UsedSettings:
    current = settings.current_user_settings()
    names = [
        name
        for name in UserSettings.model_fields
        if setting_group(name) in settings.tool_groups
        and (settings.user_settings is None or name in settings.user_settings.model_fields_set)
    ]
    return UsedSettings.model_validate({name: getattr(current, name) for name in names})


def settings_report(settings: ServerSettings) -> SettingsReport:
    return SettingsReport(
        settings_file=None if settings.user_settings is not None else str(settings.settings_file),
        data_dir=str(settings.data_dir),
        settings=used_settings(settings),
        vexicon=vexicon_paths(settings),
        atlas_database=str(atlas_database(settings, settings.current_user_settings()))
        if ToolGroup.atlas in settings.tool_groups
        else None,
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
