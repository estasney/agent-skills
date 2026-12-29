from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.ranges import KnownRangeDep
from agent_skills_mcp.atlas.models.inventory import RootFolder, get_folder_prefix
from agent_skills_mcp.atlas.models.ranges import RangesListed, Stage, TextRange
from agent_skills_mcp.atlas.tables.files import Content, File
from agent_skills_mcp.atlas.tables.ranges import Range


def list_pending_ranges(
    root_folder: RootFolder,
    session: Session = SessionDep,
) -> RangesListed:
    """
    List the ranges of the listed files below a root folder that are not done.
    The reply has the R ids that wait for marks in `unmarked` and the R ids that wait for resolutions in `unresolved`.
    It has the number of ranges that are done.
    """
    stages = session.execute(
        select(Range.id, Range.stage)
        .join(Range.content)
        .join(Content.file)
        .where(Range.is_current, File.is_inside(get_folder_prefix(root_folder)))
        .order_by(Range.id)
    ).all()
    return RangesListed(
        unmarked=[range_id for range_id, stage in stages if stage is Stage.mark],
        unresolved=[range_id for range_id, stage in stages if stage is Stage.resolve],
        done=sum(stage is Stage.done for _, stage in stages),
    )


def read_range(
    known_range: Range = KnownRangeDep,
    session: Session = SessionDep,
) -> TextRange:
    """
    Read the text of one range.
    The reply has the stage of the range, the absolute path of the file, the line where the range starts, and the text.
    The text is the one that the last ingest read.
    """
    text_range = session.execute(
        select(Range.id.label("range"), Range.stage, File.path, Range.line, Range.text)
        .join(Range.content)
        .join(Content.file)
        .where(Range.id == known_range.id)
    ).one()
    return TextRange.model_validate(text_range, from_attributes=True)
