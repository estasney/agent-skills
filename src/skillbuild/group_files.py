import tomllib
from pathlib import Path

from pydantic import TypeAdapter

from agent_skills_mcp.settings import ToolGroup
from skillbuild.models import GroupFiles, ServerUse
from skillbuild.tools import read_tool_names


def load_group_files(catalog: Path) -> dict[ToolGroup, GroupFiles]:
    config = tomllib.loads((catalog / "server" / "pyproject.toml").read_text(encoding="utf-8"))
    return TypeAdapter(dict[ToolGroup, GroupFiles]).validate_python(config["tool"]["agent-skills-mcp"]["group_files"])


def list_unused_folders(catalog: Path, server: ServerUse) -> list[Path]:
    return [files.folder for group, files in load_group_files(catalog).items() if group not in server.tool_groups]


def read_group_tools(catalog: Path, server: ServerUse) -> dict[ToolGroup, list[str]]:
    return {
        group: read_tool_names(catalog / "server" / files.folder / files.tools)
        for group, files in load_group_files(catalog).items()
        if group in server.tool_groups
    }
