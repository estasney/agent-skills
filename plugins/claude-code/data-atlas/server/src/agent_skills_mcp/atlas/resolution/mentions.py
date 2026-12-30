from collections.abc import Sequence
from dataclasses import asdict, dataclass
from itertools import groupby
from typing import NewType

from sqlalchemy import Row, Select, bindparam, func, select, update
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.ids import MentionId, RangeId
from agent_skills_mcp.atlas.models.mentions import Candidate, UnresolvedMention
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.search.similar import SimilarEntity
from agent_skills_mcp.atlas.tables.base import TextsFromJson
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.files import Content
from agent_skills_mcp.atlas.tables.quotes import Quote
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


def select_unresolved_mentions(range_id: RangeId) -> Select[MentionId, NormalizedName, list[str]]:
    """Each unresolved mention of a range: its id, its normalized name, and each exact text of its quotes one time."""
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
    """Each mention with the entities that have a name like its name. `similar` is in the order of the names."""
    candidates = {
        queried_name: [Candidate.model_validate(each, from_attributes=True) for each in alike]
        for queried_name, alike in groupby(similar, key=lambda each: each.queried_name)
    }
    return [
        UnresolvedMention(id=mention_id, quotes=sorted(quotes), candidates=candidates.get(normalized_name, []))
        for mention_id, normalized_name, quotes in mentions
    ]


MentionIdOfRange = NewType("MentionIdOfRange", str)
"""An M id that a dependency verified: a mention of the range of the call."""
MentionIdOfDoneRange = NewType("MentionIdOfDoneRange", str)
"""An M id that a dependency verified: a mention of a range that is done."""
KnownEntityId = NewType("KnownEntityId", str)
"""A Q id that a dependency verified: an entity of the database."""


@dataclass(frozen=True)
class VerifiedResolution:
    """A resolution whose mention and entity the dependencies verified."""

    mention: MentionIdOfRange | MentionIdOfDoneRange
    entity: KnownEntityId


def store_resolutions(session: Session, verified_resolutions: Sequence[VerifiedResolution]) -> None:
    """
    Give each mention the entity of its resolution. A merged id gives the entity that it was merged into.
    The triggers of the database add the aliases and finish the range.
    """
    redirect_target = select(Entity.redirect_target_id).where(Entity.id == bindparam("entity")).scalar_subquery()
    session.connection().execute(
        update(Mention).where(Mention.id == bindparam("mention")).values(entity_id=redirect_target),
        [asdict(resolution) for resolution in verified_resolutions],
    )
