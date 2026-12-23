from pathlib import Path

from agent_skills_mcp.atlas.obstacle import Obstacle


def find_missing_files(root: Path) -> Obstacle | None:
    if (root / "pyproject.toml").is_file():
        return None
    return Obstacle(f"Data Atlas cannot start. Its files are missing from {root}. Install the plugin again.")
