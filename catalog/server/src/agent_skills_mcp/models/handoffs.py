from pydantic import BaseModel, Field


class HandoffSummary(BaseModel):
    name: str = Field(description="Filename to pass to read_handoff.")
    modified: str = Field(description="Local modification time.")
