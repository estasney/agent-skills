import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import AwareDatetime
from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import parse_bare_name
from agent_skills_mcp.atlas.claims import Claim, Report, Script
from agent_skills_mcp.atlas.index import add_records
from agent_skills_mcp.atlas.refs import GlossaryRef, key_of
from agent_skills_mcp.atlas.statements import GlossaryDeclaration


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


def default_glossary(project: Project) -> GlossaryDeclaration:
    """The default glossary of a project. Its key is the project id as a bare name, and its name is the project id."""
    bare = parse_bare_name("-".join(re.findall("[a-z0-9]+", project.id.lower())))
    return GlossaryDeclaration(kind="glossary", ref=GlossaryRef(kind="glossary", glossary=bare), name=project.id)


def default_glossary_claim(project: Project, recorded: AwareDatetime) -> Claim:
    """The declaration of the default glossary, by the script that adds the project."""
    return Claim.record(
        default_glossary(project),
        Report(kind="report", origin="locate", content=f"The default glossary of project {project.id}."),
        Script(kind="script", name="locate"),
        recorded,
    )


def add_project(connection: Connection, project: Project, recorded: AwareDatetime) -> None:
    """Add a new project with its default glossary. A known project stays as it is."""
    added = connection.execute(
        insert(orm.Project).values(id=project.id, origin=project.origin).on_conflict_do_nothing()
    ).rowcount
    if added:
        connection.execute(
            insert(orm.DefaultGlossary).values(project=project.id, glossary=key_of(default_glossary(project).ref))
        )
        add_records(connection, project.id, [default_glossary_claim(project, recorded)])


def project_exists(connection: Connection, project: str) -> bool:
    return connection.scalar(select(orm.Project.id).where(orm.Project.id == project)) is not None
