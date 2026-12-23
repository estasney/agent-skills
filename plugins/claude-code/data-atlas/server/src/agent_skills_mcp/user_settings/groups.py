from collections.abc import Collection

from agent_skills_mcp.models.settings import AtlasSettings, VexiconSettings
from agent_skills_mcp.settings import ToolGroup


def list_group_settings(group: ToolGroup) -> list[str]:
    match group:
        case ToolGroup.atlas:
            return list(AtlasSettings.model_fields)
        case ToolGroup.vexicon:
            return list(VexiconSettings.model_fields)
        case ToolGroup.handoffs:
            return []


def list_served_settings(groups: Collection[ToolGroup]) -> frozenset[str]:
    return frozenset(name for group in groups for name in list_group_settings(group))
