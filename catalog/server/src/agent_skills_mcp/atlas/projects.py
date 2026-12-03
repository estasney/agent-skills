"""
The atlas of a project. The server picks the atlas directory from the project, so that no one names it.

A project is the git repository that holds the agent's working directory, or that directory when no repository
holds it. Its atlas lives under the data directory, named by the project's folder and a short hash of its
identity: the URL of its `origin` remote, so that each clone of one repository shares one atlas, or else its path.
"""

import hashlib
import subprocess
from pathlib import Path


def git(directory: Path, *arguments: str) -> str | None:
    """The trimmed output of a git command in the directory, or None when git fails or is missing."""
    try:
        done = subprocess.run(
            ["git", "-C", str(directory), *arguments], capture_output=True, text=True, check=False, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def project_root(working_dir: Path) -> Path:
    """The top of the git repository that holds the directory, or the directory itself."""
    top = git(working_dir, "rev-parse", "--show-toplevel")
    return Path(top) if top else working_dir.resolve()


def project_identity(root: Path) -> str:
    return git(root, "remote", "get-url", "origin") or str(root)


def atlas_dir_of(atlases: Path, working_dir: Path) -> Path:
    root = project_root(working_dir)
    digest = hashlib.sha256(project_identity(root).encode()).hexdigest()[:8]
    return atlases / f"{root.name or 'root'}-{digest}"


def open_atlas_dir(atlas_dir: Path) -> bool:
    """Create the directory as a git repository when it is missing. True when it is new."""
    if (atlas_dir / ".git").exists():
        return False
    atlas_dir.mkdir(parents=True, exist_ok=True)
    if git(atlas_dir, "init", "--quiet") is None:
        raise OSError(f"git init failed in {atlas_dir}")
    return True
