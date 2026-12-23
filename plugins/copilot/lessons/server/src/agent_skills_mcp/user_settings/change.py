from collections.abc import Collection
from typing import Annotated, Any

from pydantic import ConfigDict, Field, create_model

from agent_skills_mcp.models.base import Model
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ToolGroup
from agent_skills_mcp.user_settings.groups import list_served_settings


class SettingsChange(Model):
    model_config = ConfigDict(extra="forbid")

    remove: list[str] | None = Field(
        default=None,
        description="Keys to delete from the file because they are not settings, such as a misspelled one.",
    )

    def list_changes(self) -> dict[str, object]:
        return self.model_dump(exclude={"remove"}, exclude_none=True)


def build_settings_change(groups: Collection[ToolGroup]) -> type[SettingsChange]:
    served = list_served_settings(groups)
    fields: dict[str, Any] = {  # pyright: ignore[reportExplicitAny]
        name: (Annotated[field.annotation | None, Field(description=field.description), *field.metadata], None)
        for name, field in UserSettings.model_fields.items()
        if name in served
    }
    return create_model(SettingsChange.__name__, __base__=SettingsChange, __module__=__name__, **fields)
