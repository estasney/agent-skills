from agent_skills_mcp.atlas.models.base import ClosedModel
from agent_skills_mcp.atlas.models.ids import EntityId, ItemId


class Candidate(ClosedModel):
    id: EntityId
    label: str
    description: str


class ItemWithCandidates(ClosedModel):
    id: ItemId
    quotes: list[str]
    candidates: list[Candidate]
