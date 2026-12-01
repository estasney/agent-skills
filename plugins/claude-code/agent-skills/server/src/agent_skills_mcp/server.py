"""MCP server for the agent-skills features that each harness does not provide itself."""

import os
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from platformdirs import user_data_dir
from pydantic import Field

from agent_skills_mcp.handoffs import HandoffListing, HandoffStore
from agent_skills_mcp.settings import SettingsReport, load_settings
from agent_skills_mcp.vexicon import vexicon_paths, vexicon_proxy

ProjectDir = Annotated[str, Field(description="Absolute path of the project's working directory")]


def data_root() -> Path:
    """Return the shared data directory: $AGENT_SKILLS_DATA_DIR, else the platform's user data directory."""
    match os.environ.get("AGENT_SKILLS_DATA_DIR"):
        case str(value) if value:
            return Path(value).expanduser()
        case _:
            return Path(user_data_dir("agent-skills", appauthor=False))


def build_server(data_dir: Path) -> FastMCP:
    store = HandoffStore(data_dir / "handoffs")
    settings_file = data_dir / "settings.yaml"
    settings = load_settings(settings_file)
    paths = vexicon_paths(data_dir)
    mcp = FastMCP(
        "agent-skills",
        instructions="Shared storage and settings for agent-skills features, such as handoff notes, "
        "that every harness can read.",
    )

    @mcp.tool
    def get_settings() -> SettingsReport:
        """Return the user's agent-skills settings and the file that holds them."""
        return SettingsReport(
            settings_file=str(settings_file),
            data_dir=str(data_dir),
            settings=load_settings(settings_file),
            vexicon=paths,
        )

    @mcp.tool
    def list_handoffs(
        project_dir: ProjectDir,
        query: Annotated[str | None, Field(description="Keep only handoffs whose name or text holds this")] = None,
    ) -> HandoffListing:
        """List the project's handoff notes, newest first."""
        return store.list(project_dir, query)

    @mcp.tool
    def save_handoff(
        project_dir: ProjectDir,
        title: Annotated[str, Field(description="Session name or a three-word slug for the filename")],
        content: Annotated[str, Field(description="The full handoff note in Markdown")],
    ) -> str:
        """Save a new handoff note for the project and return its path."""
        return str(store.save(project_dir, title, content))

    @mcp.tool
    def read_handoff(
        project_dir: ProjectDir,
        name: Annotated[str, Field(description="A filename from list_handoffs")],
    ) -> str:
        """Return the text of one handoff note."""
        return store.read(project_dir, name)

    if settings.vexicon:
        mcp.mount(vexicon_proxy(paths, settings), namespace="vexicon")
    return mcp


def main() -> None:
    """Serve over stdio."""
    build_server(data_root()).run(transport="stdio", show_banner=False)
