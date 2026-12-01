from pydantic import Field

from agent_skills_mcp.models.base import Model


class HandoffSummary(Model):
    name: str = Field(description="Filename to pass to read_handoff.")
    modified: str = Field(description="Local modification time.")
