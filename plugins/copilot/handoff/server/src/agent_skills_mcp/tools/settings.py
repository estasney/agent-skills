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
    return SettingsReport(
        settings_file=None if settings.user_settings is not None else str(settings.settings_file),
        data_dir=str(settings.data_dir),
        settings=settings.current_user_settings(),
        vexicon=vexicon_paths(settings),
    )


@record_tool
async def get_settings(
    ctx: Context,
    settings: ServerSettings = GetServerSettingsDep,
) -> SettingsReport:
    """Return the user's agent-skills settings, the file that holds them, and the vexicon paths."""
    return settings_report(settings)


@plain_tool
async def update_settings(
    ctx: Context,
    lessons_space: Annotated[
        str | None, Field(description="Vexicon space where the learn skill stores lessons.")
    ] = None,
    embedding_repo_id: Annotated[
        str | None,
        Field(description="Model a skill uses when it creates a space. A space keeps the model it was created with."),
    ] = None,
    device: Annotated[
        Literal["auto", "cpu", "cuda"] | None, Field(description="Device that runs the embedding model.")
    ] = None,
    vexicon: Annotated[
        bool | None, Field(description="Mount the vexicon knowledge store. Takes effect on restart.")
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """Change the user's agent-skills settings in `settings.yaml`. Only the settings you pass change. Use it only when the user asks."""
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
