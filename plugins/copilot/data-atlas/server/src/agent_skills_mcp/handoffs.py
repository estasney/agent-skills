from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from agent_skills_mcp.models.base import is_handoff_name
from agent_skills_mcp.models.handoffs import HandoffSummary
from agent_skills_mcp.models.names import HandoffName, ProjectName, Slug


@dataclass(frozen=True)
class HandoffStore:
    """One directory per project under `root`, keyed by project name, so every harness and checkout shares it.

    A handoff named `<name>` is stored as `<name>.md`.
    """

    root: Path

    def get_directory(self, project: ProjectName) -> Path:
        directory = self.root / project
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def list_handoffs(self, project: ProjectName, query: str | None = None) -> list[HandoffSummary]:
        """Newest first. `query` keeps handoffs whose name or text holds it, ignoring case."""
        paths = sorted(self.get_directory(project).glob("*.md"), key=lambda path: path.stat().st_mtime, reverse=True)
        needle = query.casefold() if query else None
        return [
            HandoffSummary(
                name=HandoffName(path.stem),
                modified=datetime.fromtimestamp(path.stat().st_mtime).astimezone().replace(microsecond=0),
            )
            for path in paths
            if is_handoff_name(path.stem)
            and (
                needle is None
                or needle in path.stem.casefold()
                or needle in path.read_text(encoding="utf-8").casefold()
            )
        ]

    def save_handoff(self, project: ProjectName, slug: Slug, content: str, now: datetime | None = None) -> Path:
        """Names the handoff `<timestamp>-<slug>`, so names sort by creation time."""
        stamp = (now or datetime.now().astimezone()).strftime("%Y%m%dT%H%M%S")
        path = self.get_directory(project) / f"{stamp}-{slug}.md"
        path.write_text(content, encoding="utf-8")
        return path

    def read_handoff(self, project: ProjectName, name: HandoffName) -> str:
        return (self.get_directory(project) / f"{name}.md").read_text(encoding="utf-8")
