from datetime import datetime

from pydantic import AwareDatetime, Field

from agent_skills_mcp.models.base import Model
from agent_skills_mcp.models.names import HandoffName


def get_local_now() -> datetime:
    return datetime.now().astimezone()


class HandoffSummary(Model):
    name: HandoffName = Field(description="Name of the handoff.")
    modified: AwareDatetime = Field(default_factory=get_local_now, description="Modification time with its UTC offset.")
