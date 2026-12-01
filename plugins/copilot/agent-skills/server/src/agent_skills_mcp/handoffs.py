from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class HandoffListing:
    directory: str
    handoffs: list[str]


@dataclass(frozen=True)
class HandoffStore:
    """One directory per project under `root`, keyed by project name, so every harness and checkout shares it."""

    root: Path

    def get_directory(self, project: str) -> Path:
        directory = self.root / project
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def list_handoffs(self, project: str, query: str | None = None) -> HandoffListing:
        """Newest first. `query` keeps handoffs whose name or text holds it, ignoring case."""
        directory = self.get_directory(project)
        paths = sorted(directory.glob("*.md"), key=lambda path: path.stat().st_mtime, reverse=True)
        needle = query.casefold() if query else None
        return HandoffListing(
            directory=str(directory),
            handoffs=[
                path.name
                for path in paths
                if needle is None or needle in path.name.casefold() or needle in path.read_text().casefold()
            ],
        )

    def save_handoff(self, project: str, slug: str, content: str, now: datetime | None = None) -> Path:
        """Names the file `<timestamp>-<slug>.md`, so names sort by creation time."""
        stamp = (now or datetime.now()).strftime("%Y%m%dT%H%M%S")
        path = self.get_directory(project) / f"{stamp}-{slug}.md"
        path.write_text(content)
        return path

    def read_handoff(self, project: str, name: str) -> str:
        path = self.get_directory(project) / name
        if not path.is_file():
            raise FileNotFoundError(f"no handoff named {name!r} in {path.parent}")
        return path.read_text()
