from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.items import ItemWithCandidates


class NamesMarked(ClosedModel):
    items: list[ItemWithCandidates]
