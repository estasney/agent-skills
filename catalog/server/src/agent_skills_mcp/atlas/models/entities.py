from agent_skills_mcp.atlas.models.base import Closed
from agent_skills_mcp.atlas.models.ids import EntityId, ItemId, RedirectedFrom


class Candidate(Closed):
    id: EntityId
    label: str
    description: str


class Hit(Closed):
    id: EntityId
    label: str
    description: str
    match: str


class Found(Closed):
    id: EntityId
    redirected_from: RedirectedFrom = None
    label: str
    description: str
    aliases: list[str]


class Mentioned(Closed):
    entity: EntityId
    redirected_from: RedirectedFrom = None
    item: ItemId
    file: str
    line: int
    quote: str
