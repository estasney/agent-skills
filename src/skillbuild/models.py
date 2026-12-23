import json
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ResultLimit, ToolGroup


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Author(Strict):
    name: str
    email: str


class Marketplace(Strict):
    """The marketplace in `catalog/marketplace.yaml`. It lists every plugin and has what the plugins share."""

    name: str = Field(description="Marketplace name in every marketplace file")
    homepage: str
    author: Author


class ToolRegistry(Strict):
    texts: str = Field(description="TOML file of `source` with the texts of each tool under `tools`")
    names: str = Field(description="JSON file of `catalog/server` that the build writes with the tool names")


class Bundle(Strict):
    source: str = Field(description="Folder to copy, relative to `catalog/server`")
    include: list[str] = Field(min_length=1, description="Files and folders of `source` to copy")
    shared: dict[str, str] = Field(
        default_factory=dict,
        description="Files of `catalog/server` that the build first copies into `source`, each with its path there",
    )
    tools: ToolRegistry | None = Field(default=None, description="Where the texts and the names of its tools are")


class ServerUse(Strict):
    tool_groups: list[ToolGroup] = Field(min_length=1, description="Server tool groups this plugin turns on")


class Plugin(Strict):
    """One plugin of the marketplace, from `catalog/plugins/<name>.yaml`."""

    name: str = Field(description="Plugin name in its manifest and in every marketplace file")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str
    skills: list[str] = Field(min_length=1, description="Skill directory names under `catalog/skills/`")
    agents: list[str] = Field(
        default_factory=list, description="Subagent names. Each one is the template `catalog/agents/<name>.md.j2`"
    )
    server: ServerUse | None = Field(
        default=None,
        description="Bundle the shared MCP server, its MCP config and the harness's server hooks into this plugin",
    )
    user_settings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_user_settings(self) -> "Plugin":
        if unknown := set(self.user_settings) - set(UserSettings.model_fields):
            raise ValueError(f"No user setting is named {', '.join(sorted(unknown))}")
        if self.user_settings and self.server is None:
            raise ValueError("user_settings needs server")
        return self


class ServerHooks(Strict):
    source: Path = Field(
        description="Template of the hooks file in this harness's own format, relative to `catalog/`. "
        "`projects` holds the bundled uv projects, relative to the plugin's directory. "
        "`sync_command` holds the words of the command that installs one. The project folder follows them."
    )
    sync_seconds: PositiveInt = Field(default=300, description="Longest time that the install of one project may take")
    manifest_field: str | None = Field(
        default=None,
        description="Manifest key that points at `hooks/hooks.json`, for a harness that does not find it there itself",
    )


class Variables(Strict):
    """Template variables. Every harness must set every one."""

    plugin_root: str = Field(description="Variable that holds the installed plugin directory in MCP config")
    skill_dir_note: str | None = Field(
        description="Sentence that explains a placeholder in `script`, or null when the harness expands the path"
    )
    tool_prefix: str = Field(
        description="Prefix of a plugin's MCP tool names in tool permissions and in a subagent's tool list. "
        "`{plugin}` becomes the plugin name"
    )
    subagent: str = Field(
        description="How a skill names one of its plugin's subagents. "
        "`{plugin}` becomes the plugin name, and `{name}` the subagent name"
    )
    subagent_tool: str = Field(
        description="How a skill names the tool that starts a subagent, after `Start a subagent with`"
    )
    agent_name: str = Field(description="Name the skills use for the agent")
    arguments: str = Field(description="Text that stands for the user's skill arguments")
    shell: str = Field(description="Code fence language for shell commands, such as bash or powershell")
    shell_tool: str = Field(description="How a skill names the shell tool, after `Run with`")
    script: str = Field(description="Shell expression for the path of a skill script. `{name}` becomes the file name")
    reconnect: str = Field(description="How the user restarts the plugin's MCP server, after `the user`")


class ModelTiers(Strict):
    """The model each subagent tier runs on, in the harness's own model syntax. Templates read it as `models`."""

    small: str = Field(description="Model for extraction subagents")
    mid: str = Field(description="Model for subagents that write from extracted facts")
    top: str = Field(description="Model for subagents that verify the work of the other tiers")
    small_batch_tokens: PositiveInt = Field(
        description="Estimated tokens of file text that one small-model subagent reads in one batch. "
        "Start with the most prompt tokens that the small model bills at its base rate. "
        "Use its context window instead when it has no higher rate. "
        "Then subtract the subagent's own system prompt, tool definitions and messages."
    )


class UserConfig(Strict):
    manifest_field: str
    reference: str


class AgentLayout(Strict):
    directory: Path = Field(description="Directory for subagent files, relative to a plugin's directory")
    suffix: str = Field(description="File name suffix of a subagent file, after the subagent name")
    models: ModelTiers


class Harness(Strict):
    """What one harness gets and where its files go, from `catalog/harnesses/<name>.yaml`."""

    name: str = Field(description="Value of the `harness` template variable")
    plugins_dir: Path = Field(
        description="Directory that holds one directory per plugin, relative to the repository root. "
        "The build replaces it."
    )
    manifest: Path = Field(description="Manifest path, relative to a plugin's directory")
    marketplace: Path = Field(description="Marketplace file path, relative to the repository root")
    plugins: list[str] = Field(min_length=1, description="Plugin names under `catalog/plugins/`")
    manifest_fields: dict[str, object] = Field(default_factory=dict, description="Extra fields for every manifest")
    server_hooks: ServerHooks | None = Field(
        default=None,
        description="Hooks for a plugin that bundles the server. The build writes them to `hooks/hooks.json` in it.",
    )
    agents: AgentLayout = Field(description="Where subagent files go and which model each tier runs on")
    user_config: UserConfig | None = None
    result_limits: list[ResultLimit] = Field(
        min_length=1,
        description="The harness's documented limits on one text tool result, each with the environment variable "
        "that changes it, if any. The server reads that variable at run time and pages long results to fit every "
        "limit.",
    )
    variables: Variables


class McpServer(Strict):
    type: Literal["stdio"] = "stdio"
    command: str
    args: list[str] = Field(
        default_factory=list,
        description="`{plugin_root}` becomes the harness's `plugin_root` variable. "
        "`{tool_groups}` becomes the plugin's tool groups, separated by commas. "
        "`{result_limits}` becomes the harness's result limits as JSON.",
    )
    group_args: dict[ToolGroup, list[str]] = Field(
        default_factory=dict,
        description="More arguments for a plugin that turns on the tool group. Takes the same placeholders as "
        "`args`, and `{bundle}` becomes the folder of the group's bundled project, relative to the plugin's directory.",
    )
    env: dict[str, str] = Field(default_factory=dict, description="Takes the same placeholders as `args`")

    def build_manifest_entry(
        self,
        plugin_root: str,
        tool_groups: list[ToolGroup],
        bundles: Mapping[str, str],
        result_limits: list[ResultLimit],
        extra_env: Mapping[str, str],
    ) -> dict[str, object]:
        limits = json.dumps([limit.model_dump(mode="json", exclude_none=True) for limit in result_limits])

        def expand(text: str) -> str:
            return (
                text.replace("{plugin_root}", plugin_root)
                .replace("{tool_groups}", ",".join(tool_groups))
                .replace("{result_limits}", limits)
            )

        return {
            "type": self.type,
            "command": self.command,
            "args": [
                *(expand(arg) for arg in self.args),
                *(
                    expand(arg.replace("{bundle}", bundles[group]))
                    for group in tool_groups
                    if group in bundles
                    for arg in self.group_args.get(group, [])
                ),
            ],
            **(
                {"env": env}
                if (env := {**{key: expand(value) for key, value in self.env.items()}, **extra_env})
                else {}
            ),
        }


class McpConfig(Strict):
    """The MCP servers of every plugin that bundles the server, from `catalog/mcp.yaml`."""

    servers: dict[str, McpServer] = Field(
        description="Server name to its entry. `{plugin}` in a name becomes the plugin name, "
        "so that two installed plugins never register the same server name"
    )


def load_yaml[T: BaseModel](model: type[T], path: Path) -> T:
    return model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def build_schemas() -> dict[str, dict[str, object]]:
    return {
        "marketplace.schema.json": Marketplace.model_json_schema(),
        "plugin.schema.json": Plugin.model_json_schema(),
        "harness.schema.json": Harness.model_json_schema(),
        "mcp.schema.json": McpConfig.model_json_schema(),
    }
