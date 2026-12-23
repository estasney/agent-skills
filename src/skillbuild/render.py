import shutil
from collections.abc import Mapping
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import TypeAdapter

from agent_skills_mcp.uv_commands import build_sync_command
from skillbuild.models import ServerHooks


def create_environment(catalog: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(catalog, encoding="utf-8"),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def list_skill_files(skill: Path) -> list[Path]:
    return sorted(
        path for path in skill.rglob("*") if path.is_file() and "__pycache__" not in path.relative_to(skill).parts
    )


def check_skill(skill: Path) -> None:
    if not (skill / "SKILL.md.j2").is_file() and not (skill / "SKILL.md").is_file():
        raise FileNotFoundError(f"skill {skill.name!r} has no SKILL.md or SKILL.md.j2 in {skill}")


def write_rendered(env: Environment, catalog: Path, source: Path, target: Path, context: Mapping[str, object]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(env.get_template(source.relative_to(catalog).as_posix()).render(context), encoding="utf-8")


def render_skill(env: Environment, catalog: Path, name: str, dest: Path, context: Mapping[str, object]) -> None:
    skill = catalog / "skills" / name
    check_skill(skill)
    for source in list_skill_files(skill):
        target = dest / source.relative_to(skill)
        match source.suffix:
            case ".j2":
                write_rendered(env, catalog, source, target.with_suffix(""), context)
            case _:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)


def render_agent(env: Environment, catalog: Path, name: str, dest: Path, context: Mapping[str, object]) -> None:
    source = catalog / "agents" / f"{name}.md.j2"
    if not source.is_file():
        raise FileNotFoundError(f"subagent {name!r} has no {source}")
    write_rendered(env, catalog, source, dest, context)


def render_hooks(env: Environment, hooks: ServerHooks) -> dict[str, object]:
    text = env.get_template(hooks.source.as_posix()).render(
        sync_command=build_sync_command(), sync_seconds=hooks.sync_seconds
    )
    return TypeAdapter(dict[str, object]).validate_json(text)
