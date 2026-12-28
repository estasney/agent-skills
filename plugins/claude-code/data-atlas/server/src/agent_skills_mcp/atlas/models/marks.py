from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.mentions import MentionWithCandidates


class NamesMarked(ClosedModel):
    mentions: list[MentionWithCandidates]
