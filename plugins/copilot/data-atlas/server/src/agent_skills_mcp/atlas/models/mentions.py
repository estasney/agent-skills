from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import EntityId, MentionId


class Candidate(ClosedModel):
    id: EntityId
    label: str
    description: str


class MentionWithCandidates(ClosedModel):
    id: MentionId
    quotes: list[str]
    candidates: list[Candidate]
