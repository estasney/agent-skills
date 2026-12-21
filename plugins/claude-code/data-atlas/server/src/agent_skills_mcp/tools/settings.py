from collections.abc import Collection
from typing import Annotated, Literal

from fastmcp.exceptions import ToolError
from fastmcp.server.context import Context
from fastmcp.tools import Tool, ToolResult
from fastmcp.tools.tool_transform import ArgTransform
from pydantic import Field, PositiveInt

from agent_skills_mcp.atlas.proxy import atlas_database
from agent_skills_mcp.deps import GetServerSettingsDep
from agent_skills_mcp.models.settings import SettingsReport, UsedSettings, UserSettings
from agent_skills_mcp.settings import (
    BadRemoval,
    BadSettings,
    ServerSettings,
    ToolGroup,
    save_user_settings,
    setting_group,
)
from agent_skills_mcp.text_tools import plain_tool, record_tool
from agent_skills_mcp.vexicon import vexicon_paths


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
    try:
        return settings_report(settings)
    except (OSError, BadSettings) as error:
        raise ToolError(str(error)) from error


@plain_tool
async def update_settings(
    ctx: Context,
    *,
    lessons_space: str | None = None,
    embedding_repo_id: Annotated[str | None, Field(description="A space keeps the model it was created with.")] = None,
    device: Literal["auto", "cpu", "cuda"] | None = None,
    vexicon: bool | None = None,
    atlas_database: Annotated[
        str | None, Field(description="Data Atlas database file. A relative path is relative to the data directory.")
    ] = None,
    atlas_range_max: Annotated[
        PositiveInt | None, Field(description="Most code points of file text in one Data Atlas range.")
    ] = None,
    atlas_lease_seconds: Annotated[
        PositiveInt | None,
        Field(description="Seconds that a Data Atlas range stays held after each successful call on it."),
    ] = None,
    atlas_trigram_threshold: Annotated[
        float | None,
        Field(
            gt=0,
            le=1,
            description="Lowest trigram similarity at which Data Atlas search gives a similar name. "
            "A higher value gives fewer names.",
        ),
    ] = None,
    remove: Annotated[
        list[str] | None,
        Field(description="Keys to delete from the file because they are not settings, such as a misspelled one."),
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """Change the user's agent-skills settings. Only the settings you pass change. Use only when the user asks.
    A change to vexicon or to Data Atlas takes effect on restart.
    It also repairs a wrong settings file: pass a correct value, or remove a key that is not a setting. A file that is not valid YAML is
    kept under another name, and a new file gets only the settings you pass."""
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
    if not changes and not remove:
        return ToolResult(content="No setting given. Nothing changed.", is_error=True)
    try:
        broken = save_user_settings(settings.settings_file, changes, remove or (), settings.tool_groups)
    except (OSError, BadRemoval, BadSettings) as error:
        return ToolResult(content=f"Nothing was saved. {error}", is_error=True)
    done = [
        *([f"Saved {', '.join(changes)} to {settings.settings_file}"] if changes else []),
        *([f"Removed {', '.join(dict.fromkeys(remove))} from {settings.settings_file}"] if remove else []),
        *(
            [f"The old file was not valid, so it is now {broken}. Settings not passed use their defaults"]
            if broken
            else []
        ),
    ]
    return ToolResult(content=". ".join(done))


SETTINGS_TOOLS = [get_settings]


def settings_file_tools(groups: Collection[ToolGroup]) -> list[Tool]:
    names = {name: setting_group(name) in groups for name in UserSettings.model_fields}
    return (
        [
            Tool.from_tool(
                update_settings,
                transform_args={name: ArgTransform(hide=True) for name, served in names.items() if not served},
            )
        ]
        if any(names.values())
        else []
    )
