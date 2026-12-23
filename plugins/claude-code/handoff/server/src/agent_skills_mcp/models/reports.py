from pydantic import Field, SerializerFunctionWrapHandler, model_serializer

from agent_skills_mcp.models.base import Model
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.models.vexicon import VexiconPaths


class UsedSettings(UserSettings):
    @model_serializer(mode="wrap")
    def dump_given(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        dumped: dict[str, object] = handler(self)
        return {name: value for name, value in dumped.items() if name in self.model_fields_set}


class SettingsReport(Model):
    settings_file: str | None = Field(
        description="Edit this YAML file to change a setting. Missing keys use the defaults. None: the harness "
        "stores the settings."
    )
    data_dir: str
    settings: UsedSettings = Field(
        description="The user's settings that this server uses: those of the tool groups it serves, and on a harness "
        "that stores the settings, only those the harness passes."
    )
    vexicon: VexiconPaths
    atlas_database: str | None = Field(
        description="Data Atlas database file in use. None: this server does not serve Data Atlas."
    )
