from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.ranges import RangeWork
from agent_skills_mcp.atlas.ranges.candidates import describe_mentions_with_candidates
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.ranges import Range


def read_range_work(session: Session, settings: Settings, text_range: Range) -> RangeWork:
    return RangeWork(
        range=text_range.id,
        stage=text_range.stage,
        path=text_range.content.file.path,
        line=text_range.line,
        text=text_range.text,
        mentions=describe_mentions_with_candidates(session, settings, text_range.unresolved),
    )
