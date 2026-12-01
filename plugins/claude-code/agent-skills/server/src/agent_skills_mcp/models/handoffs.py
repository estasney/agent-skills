from datetime import datetime

from pydantic import AwareDatetime, Field

from agent_skills_mcp.models.base import Model


def get_local_now() -> datetime:
    return datetime.now().astimezone()


class HandoffSummary(Model):
    name: str = Field(description="Name of the handoff.")
    modified: AwareDatetime = Field(default_factory=get_local_now, description="Modification time with its UTC offset.")
