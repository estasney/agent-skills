from sqlalchemy import Select, select

from agent_skills_mcp.atlas.models import Stage
from agent_skills_mcp.atlas.tables import Range


def select_free_ranges(now: int) -> Select[Range]:
    """The ranges with work that no agent holds at a time. A range that waits for resolve comes before one to mark."""
    return (
        select(Range)
        .where(Range.is_current, Range.stage != Stage.done, Range.held_until <= now)
        .order_by(Range.stage != Stage.resolve, Range.file_id, Range.start)
    )
