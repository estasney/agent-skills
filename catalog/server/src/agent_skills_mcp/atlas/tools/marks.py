from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import SessionDep
from agent_skills_mcp.atlas.deps.marks import VerifiedMarks, VerifiedMarksDep
from agent_skills_mcp.atlas.deps.ranges import RangeToMarkDep
from agent_skills_mcp.atlas.models.marks import MarksStored
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.recognition.marks import store_marks
from agent_skills_mcp.atlas.tables.ranges import Range


def mark_range(
    known_range: Range = RangeToMarkDep,
    verified_marks: VerifiedMarks = VerifiedMarksDep,
    session: Session = SessionDep,
) -> MarksStored:
    """
    Mark each place where the text of a range at the mark stage has a name.
    All marks of one name in the range are one mention.
    One directive that matches no place or more than one place fails the whole call, and the call marks nothing.
    The error names each such directive.
    Correct them and send all directives again.
    A mark that the range already has stays as it is.
    The reply has the number of marks that the call stored. It equals the number of directives.
    When `marks_complete` is true, the range goes to the resolve stage.
    A range with no mention to resolve is done.
    """
    store_marks(session, known_range.id, verified_marks.marks)
    if verified_marks.complete:
        known_range.stage = Stage.resolve
    session.commit()
    return MarksStored(marks_stored=len(verified_marks.marks))
