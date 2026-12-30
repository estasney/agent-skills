from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import NewType

from sqlalchemy import Row, Select, bindparam, func, select, update
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.entities.known import KnownEntityId
from agent_skills_mcp.atlas.models.ids import MentionId, RangeId
from agent_skills_mcp.atlas.models.mentions import Candidate, UnresolvedMention
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.search.similar import SimilarEntity
from agent_skills_mcp.atlas.tables.base import TextsFromJson
from agent_skills_mcp.atlas.tables.files import Content
from agent_skills_mcp.atlas.tables.quotes import Quote
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


def select_unresolved_mentions(range_id: RangeId) -> Select[MentionId, NormalizedName, list[str]]:
    exact_text = Content.text_between(Quote.start, Quote.stop)
    return (
        select(Mention.id, Mention.normalized_name, func.json_group_array(exact_text.distinct(), type_=TextsFromJson()))
        .join(Mention.quotes)
        .join(Mention.range)
        .join(Range.content)
        .where(Mention.range_id == range_id, Mention.is_unresolved)
        .group_by(Mention.id)
        .order_by(Mention.id)
    )


def describe_unresolved_mentions(
    mentions: Sequence[Row[MentionId, NormalizedName, list[str]]], similar: Sequence[SimilarEntity]
) -> list[UnresolvedMention]:
    return [
        UnresolvedMention(
            id=mention_id,
            quotes=sorted(quotes),
            candidates=[
                Candidate.model_validate(each, from_attributes=True)
                for each in similar
                if each.queried_name == normalized_name
            ],
        )
        for mention_id, normalized_name, quotes in mentions
    ]


MentionIdOfMarkedRange = NewType("MentionIdOfMarkedRange", str)
"""An M id of a mention of a range whose marks are complete. A dependency found it in the database."""


@dataclass(frozen=True)
class VerifiedResolution:
    mention: MentionIdOfMarkedRange
    entity: KnownEntityId


def store_resolutions(session: Session, verified_resolutions: Sequence[VerifiedResolution]) -> None:
    """The triggers add the aliases and finish the range."""
    session.connection().execute(
        update(Mention).where(Mention.id == bindparam("mention")).values(entity_id=bindparam("entity")),
        [asdict(resolution) for resolution in verified_resolutions],
    )
