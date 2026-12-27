"""An import of one table imports each table, so the metadata is complete."""

from agent_skills_mcp.atlas.tables import base, entities, history, names, ranges

__all__ = ["base", "entities", "history", "names", "ranges"]
