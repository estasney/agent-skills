from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.inventory.survey import survey_location
from agent_skills_mcp.atlas.models.inventory import FolderLocation, InventorySurvey
from agent_skills_mcp.atlas.settings import Settings


def list_inventory(
    location: FolderLocation,
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> InventorySurvey:
    """
    Add the files at a location to the inventory.
    Call it again to pick up new and changed files.
    A changed file gets new ranges to mark and its old mentions stay.
    A file that is gone or ignored keeps its records and is no longer listed.
    The reply names in `unopened` each file that this server cannot open.
    Open the file or put it in `.gitignore`, then call it again.
    """
    survey = survey_location(session, settings, location)
    session.commit()
    return survey
