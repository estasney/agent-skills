from pathlib import Path

from agent_skills_mcp.uv_commands import build_uv_run


def build_atlas_command(root: Path) -> list[str]:
    return build_uv_run(root, ["data-atlas-mcp"], offline=False)
