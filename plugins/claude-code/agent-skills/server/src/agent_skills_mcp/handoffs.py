from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from agent_skills_mcp.errors import HandoffNotFoundError, HandoffStorageError
from agent_skills_mcp.models.handoffs import HandoffSummary


@contextmanager
def raise_storage_error(action: str, path: Path) -> Generator[None]:
    try:
        yield
    except (OSError, UnicodeDecodeError) as error:
        raise HandoffStorageError(action, str(path), error) from error


@dataclass(frozen=True)
class HandoffStore:
    """One directory per project under `root`, keyed by project name, so every harness and checkout shares it."""

    root: Path

    def get_directory(self, project: str) -> Path:
        directory = self.root / project
        with raise_storage_error("create", directory):
            directory.mkdir(parents=True, exist_ok=True)
        return directory

    def list_handoffs(self, project: str, query: str | None = None) -> list[HandoffSummary]:
        """Newest first. `query` keeps handoffs whose name or text holds it, ignoring case."""
        directory = self.get_directory(project)
        needle = query.casefold() if query else None
        with raise_storage_error("list", directory):
            paths = sorted(directory.glob("*.md"), key=lambda path: path.stat().st_mtime, reverse=True)
            return [
                HandoffSummary(name=path.name, modified=datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0))
                for path in paths
                if needle is None or needle in path.name.casefold() or needle in path.read_text().casefold()
            ]

    def save_handoff(self, project: str, slug: str, content: str, now: datetime | None = None) -> Path:
        """Names the file `<timestamp>-<slug>.md`, so names sort by creation time."""
        stamp = (now or datetime.now()).strftime("%Y%m%dT%H%M%S")
        path = self.get_directory(project) / f"{stamp}-{slug}.md"
        with raise_storage_error("write", path):
            path.write_text(content)
        return path

    def read_handoff(self, project: str, name: str) -> str:
        path = self.get_directory(project) / name
        if not path.is_file():
            raise HandoffNotFoundError(name, str(path.parent))
        with raise_storage_error("read", path):
            return path.read_text()
