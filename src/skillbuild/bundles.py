import shutil
import tomllib
from pathlib import Path

from pydantic import TypeAdapter

from agent_skills_mcp.settings import ToolGroup
from skillbuild.models import Bundle, ServerUse
from skillbuild.tools import read_tool_names


def group_bundles(catalog: Path, server: ServerUse) -> dict[str, tuple[Path, Bundle]]:
    config = tomllib.loads((catalog / "server" / "pyproject.toml").read_text(encoding="utf-8"))
    bundles = TypeAdapter(dict[str, Bundle]).validate_python(
        config.get("tool", {}).get("agent-skills-mcp", {}).get("bundles", {})
    )
    return {
        str(group): (origin, bundle)
        for group in server.tool_groups
        if (bundle := bundles.get(str(group))) is not None
        and (origin := (catalog / "server" / bundle.source).resolve()).is_dir()
    }


def map_shared_files(root: Path) -> dict[Path, Path]:
    catalog = root / "catalog"
    return {
        (origin / target).relative_to(root.resolve()): catalog / "server" / source
        for origin, bundle in group_bundles(catalog, ServerUse(tool_groups=list(ToolGroup))).values()
        for source, target in bundle.shared.items()
    }


def read_group_tools(catalog: Path, server: ServerUse) -> dict[str, list[str]]:
    return {
        group: read_tool_names(origin / bundle.tools.texts)
        for group, (origin, bundle) in group_bundles(catalog, server).items()
        if bundle.tools is not None
    }


def collect_name_files(catalog: Path) -> dict[Path, list[str]]:
    server = ServerUse(tool_groups=list(ToolGroup))
    tools = read_group_tools(catalog, server)
    return {
        Path("catalog/server") / bundle.tools.names: tools[group]
        for group, (_, bundle) in group_bundles(catalog, server).items()
        if bundle.tools is not None
    }


def list_generated_sources(root: Path) -> set[Path]:
    return map_shared_files(root).keys() | collect_name_files(root / "catalog").keys()


def find_bundle_folders(catalog: Path, server: ServerUse) -> dict[str, str]:
    return {group: f"server/{group}/{origin.name}" for group, (origin, _) in group_bundles(catalog, server).items()}


def list_server_projects(catalog: Path, server: ServerUse) -> list[str]:
    return ["server", *find_bundle_folders(catalog, server).values()]


def copy_bundles(catalog: Path, server: ServerUse, plugin_root: Path) -> None:
    for group, (origin, bundle) in group_bundles(catalog, server).items():
        target = plugin_root / "server" / group / origin.name
        for name in bundle.include:
            if (origin / name).is_dir():
                shutil.copytree(origin / name, target / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origin / name, target / name)
