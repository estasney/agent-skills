"""
A project is the git repository that holds the working directory, or that directory outside git. Clones of one
remote are one project.
"""

import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm


@dataclass(frozen=True)
class Project:
    id: str
    origin: str


def git(directory: Path, *arguments: str) -> str | None:
    """None when git fails."""
    try:
        done = subprocess.run(
            ["git", "-C", str(directory), *arguments], capture_output=True, text=True, check=False, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def project_root(working_dir: Path) -> Path:
    top = git(working_dir, "rev-parse", "--show-toplevel")
    return Path(top) if top else working_dir.resolve()


def normalize_origin(url: str) -> str:
    """Host and path, lower-case host, no scheme, user, port or `.git`."""
    url = url.strip().rstrip("/").removesuffix(".git")
    if "://" in url:
        parts = urlsplit(url)
        host, path = (parts.hostname or ""), parts.path
    elif scp := re.fullmatch(r"(?:[^@/]+@)?([^:/]+):(.*)", url):
        host, path = scp.group(1), scp.group(2)
    else:
        return url
    return f"{host.lower()}/{path.strip('/')}"


def project_of(working_dir: Path) -> Project:
    root = project_root(working_dir)
    remote = git(root, "remote", "get-url", "origin")
    origin = normalize_origin(remote) if remote else str(root)
    digest = hashlib.sha256(origin.encode()).hexdigest()[:8]
    return Project(id=f"{root.name or 'root'}-{digest}", origin=origin)


def add_project(connection: Connection, project: Project) -> None:
    connection.execute(insert(orm.Project).values(id=project.id, origin=project.origin).on_conflict_do_nothing())


def project_exists(connection: Connection, project: str) -> bool:
    return connection.scalar(select(orm.Project.id).where(orm.Project.id == project)) is not None
