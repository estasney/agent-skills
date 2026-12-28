from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.mentions import Candidate, MentionWithCandidates
from agent_skills_mcp.atlas.search.similar import find_similar_entities
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Mention


def describe_mentions_with_candidates(
    session: Session, settings: Settings, mentions: Sequence[Mention]
) -> list[MentionWithCandidates]:
    candidates: defaultdict[str, list[Candidate]] = defaultdict(list)
    for similar in find_similar_entities(session, settings, [mention.key for mention in mentions]):
        candidates[similar.key].append(Candidate.model_validate(similar.entity, from_attributes=True))
    return [
        MentionWithCandidates(id=mention.id, quotes=mention.quotes, candidates=candidates.get(mention.key, []))
        for mention in mentions
    ]
