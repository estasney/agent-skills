from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.items import Candidate, ItemWithCandidates
from agent_skills_mcp.atlas.search.similar import find_similar_entities
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Item


def describe_items_with_candidates(
    session: Session, settings: Settings, items: Sequence[Item]
) -> list[ItemWithCandidates]:
    candidates: defaultdict[str, list[Candidate]] = defaultdict(list)
    for similar in find_similar_entities(session, settings, [item.key for item in items]):
        candidates[similar.key].append(Candidate.model_validate(similar.entity, from_attributes=True))
    return [
        ItemWithCandidates(id=item.id, quotes=item.quotes, candidates=candidates.get(item.key, [])) for item in items
    ]
