from sqlalchemy import Select, select

from agent_skills_mcp.atlas.models import RangeId, Stage
from agent_skills_mcp.atlas.tables import Range


def select_current_range_ids(stage: Stage) -> Select[RangeId]:
    return select(Range.id).where(Range.is_current, Range.stage == stage)
