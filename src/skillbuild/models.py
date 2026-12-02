"""Catalog configuration models. `skillbuild` writes their JSON schemas to `catalog/schemas/`."""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Author(Strict):
    name: str
    email: str


class Plugin(Strict):
    """`catalog/plugin.yaml`: identity shared by every harness."""

    name: str = Field(description="Plugin name in every manifest and marketplace")
    marketplace: str = Field(description="Marketplace name in every marketplace file")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str
    homepage: str
    author: Author
    bundles: list[str] = Field(
        default_factory=list,
        description="Directories under `catalog/` copied as is into every plugin, such as MCP server environments",
    )


class Variables(Strict):
    """Template variables. Every harness must set every one."""

    plugin_root: str = Field(description="Variable that holds the installed plugin directory in MCP config")
    skill_dir_note: str = Field(description="Sentence that explains a placeholder in `script`, or empty when the harness expands the path")
    tool_prefix: str = Field(description="Prefix of this plugin's MCP tool names in tool permissions")
    agent_name: str = Field(description="Name the skills use for the agent")
    arguments: str = Field(description="Text that stands for the user's skill arguments")
    shell: str = Field(description="Code fence language for shell commands, such as bash or powershell")
    shell_tool: str = Field(description="How a skill names the shell tool, after `Run with`")
    script: str = Field(description="Shell expression for the path of a skill script. `{name}` becomes the file name")
    reconnect: str = Field(description="How the user restarts the plugin's MCP server, after `the user`")


class Harness(Strict):
    """`catalog/harnesses/<name>.yaml`: what one harness gets and where its files go."""

    name: str = Field(description="Value of the `harness` template variable")
    plugin_dir: Path = Field(description="Plugin output directory, relative to the repository root")
    manifest: Path = Field(description="Manifest path, relative to `plugin_dir`")
    marketplace: Path = Field(description="Marketplace file path, relative to the repository root")
    skills: list[str] = Field(min_length=1, description="Skill directory names under `catalog/skills/`")
    manifest_fields: dict[str, object] = Field(default_factory=dict, description="Extra fields for this harness's manifest")
    hooks: Path | None = Field(
        default=None,
        description="Hooks file in this harness's own format, relative to `catalog/`. "
        "The build writes it to `hooks/hooks.json` in the plugin.",
    )
    variables: Variables


class McpServer(Strict):
    type: Literal["stdio"] = "stdio"
    command: str
    args: list[str] = Field(default_factory=list, description="`{plugin_root}` becomes the harness's `plugin_root` variable")
    env: dict[str, str] = Field(default_factory=dict)

    def for_harness(self, plugin_root: str) -> dict[str, object]:
        return {
            "type": self.type,
            "command": self.command,
            "args": [arg.replace("{plugin_root}", plugin_root) for arg in self.args],
            **({"env": {key: value.replace("{plugin_root}", plugin_root) for key, value in self.env.items()}} if self.env else {}),
        }


class McpConfig(Strict):
    """`catalog/mcp.yaml`: MCP servers that every harness starts."""

    servers: dict[str, McpServer]


def load_yaml[T: BaseModel](model: type[T], path: Path) -> T:
    return model.model_validate(yaml.safe_load(path.read_text()))


def schemas() -> dict[str, dict[str, object]]:
    """JSON schemas by file name, for editors and for `--check`."""
    return {
        "plugin.schema.json": Plugin.model_json_schema(),
        "harness.schema.json": Harness.model_json_schema(),
        "mcp.schema.json": McpConfig.model_json_schema(),
    }
