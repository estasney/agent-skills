from collections.abc import Mapping
from pathlib import Path

from agent_skills_mcp.models.settings import VexiconPaths
from agent_skills_mcp.settings import ServerSettings


def build_vexicon_paths(settings: ServerSettings) -> VexiconPaths:
    return VexiconPaths(
        requirement=settings.vexicon_requirement,
        chroma=str(settings.data_dir / settings.vexicon_chroma),
        index_db=str(settings.data_dir / settings.vexicon_index_db),
    )


def find_hub_cache(env: Mapping[str, str]) -> Path:
    """The Hugging Face hub cache, as huggingface_hub resolves it."""
    if cache := env.get("HF_HUB_CACHE"):
        return Path(cache).expanduser()
    if home := env.get("HF_HOME"):
        return Path(home).expanduser() / "hub"
    if cache_home := env.get("XDG_CACHE_HOME"):
        return Path(cache_home).expanduser() / "huggingface" / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"
