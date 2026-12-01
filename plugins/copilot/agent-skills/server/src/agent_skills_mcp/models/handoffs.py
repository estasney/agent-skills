from datetime import datetime

from pydantic import Field

from agent_skills_mcp.models.base import Model


class HandoffSummary(Model):
    name: str = Field(description="File name of the handoff.")
    modified: datetime = Field(default_factory=datetime.now, description="Local modification time.")
