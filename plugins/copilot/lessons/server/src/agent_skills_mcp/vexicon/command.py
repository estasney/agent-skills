import os
from collections.abc import Mapping
from dataclasses import dataclass

from agent_skills_mcp.models.settings import VexiconSettings
from agent_skills_mcp.models.vexicon import VexiconPaths


@dataclass(frozen=True)
class VexiconCommand:
    requirement: str
    env: Mapping[str, str]


def build_vexicon_command(requirement: str, paths: VexiconPaths, settings: VexiconSettings) -> VexiconCommand:
    return VexiconCommand(
        requirement=requirement,
        env={
            **os.environ,
            "ORT_DISABLE_TELEMETRY": "1",
            "VEXICON_PERSISTENT_PATH": paths.chroma,
            "VEXICON_INDEX_DB_PATH": paths.index_db,
            "VEXICON_DEVICE": settings.device,
        },
    )
