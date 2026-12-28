"""An import of one table imports each table, so the metadata is complete."""

from agent_skills_mcp.atlas.tables import base, entities, files, history, names, quotes, ranges

__all__ = ["base", "entities", "files", "history", "names", "quotes", "ranges"]
