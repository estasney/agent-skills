import os
import re
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from platformdirs import user_data_dir
from pydantic import AfterValidator, Field

from agent_skills_mcp.handoffs import HandoffListing, HandoffStore



def parse_project_name(project_dir: str) -> str:
    name = Path(project_dir).name
    if not name or name in {".", ".."}:
        raise ValueError("must be a path that ends in a directory name")
    return name


def parse_handoff_name(name: str) -> str:
    if Path(name).name != name or not name.endswith(".md"):
        raise ValueError("must be a handoff filename from list_handoffs")
    return name


def parse_slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-") or "handoff"


ProjectDir = Annotated[
    str, AfterValidator(parse_project_name), Field(description="Absolute path of the project's working directory")
]
HandoffName = Annotated[str, AfterValidator(parse_handoff_name), Field(description="A filename from list_handoffs")]
HandoffTitle = Annotated[
    str, AfterValidator(parse_slug), Field(description="Session name or a three-word slug for the filename")
]


def data_root() -> Path:
    match os.environ.get("AGENT_SKILLS_DATA_DIR"):
        case str(value) if value:
            return Path(value).expanduser()
        case _:
            return Path(user_data_dir("agent-skills", appauthor=False))


def build_server(store: HandoffStore) -> FastMCP:
    mcp = FastMCP(
        "agent-skills",
        instructions="Shared storage for agent-skills features, such as handoff notes, that every harness can read.",
    )

    @mcp.tool
    def list_handoffs(
        project_dir: ProjectDir,
        query: Annotated[str | None, Field(description="Keep only handoffs whose name or text holds this")] = None,
    ) -> HandoffListing:
        """List the project's handoff notes, newest first."""
        return store.list_handoffs(project_dir, query)

    @mcp.tool
    def save_handoff(
        project_dir: ProjectDir,
        title: HandoffTitle,
        content: Annotated[str, Field(description="The full handoff note in Markdown")],
    ) -> str:
        """Save a new handoff note for the project and return its path."""
        return str(store.save_handoff(project_dir, title, content))

    @mcp.tool
    def read_handoff(
        project_dir: ProjectDir,
        name: HandoffName,
    ) -> str:
        """Return the text of one handoff note."""
        return store.read_handoff(project_dir, name)

    return mcp


def main() -> None:
    build_server(HandoffStore(data_root() / "handoffs")).run(transport="stdio", show_banner=False)
