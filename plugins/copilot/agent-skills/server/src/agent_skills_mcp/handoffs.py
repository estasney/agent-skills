"""Handoff notes stored in one user-level directory that every harness shares."""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class HandoffListing:
    directory: str
    handoffs: list[str]


@dataclass(frozen=True)
class HandoffStore:
    root: Path

    def directory(self, project_dir: str) -> Path:
        """Return the project's handoff directory, keyed by the project directory's name."""
        name = Path(project_dir).name
        if not name or name in {".", ".."}:
            raise ValueError(f"project_dir {project_dir!r} has no directory name")
        directory = self.root / name
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def list(self, project_dir: str, query: str | None = None) -> HandoffListing:
        """List the project's handoffs, newest first, optionally only those whose name or text holds `query`."""
        directory = self.directory(project_dir)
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

    def save(self, project_dir: str, title: str, content: str, now: datetime | None = None) -> Path:
        """Write a new handoff named `<timestamp>-<slug>.md` and return its path."""
        slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-") or "handoff"
        stamp = (now or datetime.now()).strftime("%Y%m%dT%H%M%S")
        path = self.directory(project_dir) / f"{stamp}-{slug}.md"
        path.write_text(content)
        return path

    def read(self, project_dir: str, name: str) -> str:
        """Return the text of one handoff in the project's directory."""
        directory = self.directory(project_dir)
        path = (directory / name).resolve()
        if path.parent != directory.resolve() or path.suffix != ".md" or not path.is_file():
            raise FileNotFoundError(f"no handoff named {name!r} in {directory}")
        return path.read_text()
