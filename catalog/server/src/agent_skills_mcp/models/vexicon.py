from pydantic import Field

from agent_skills_mcp.models.base import Model


class VexiconPaths(Model):
    requirement: str | None = Field(description="Pinned vexicon release, for `uvx --from` or `uv run --with`.")
    chroma: str
    index_db: str
