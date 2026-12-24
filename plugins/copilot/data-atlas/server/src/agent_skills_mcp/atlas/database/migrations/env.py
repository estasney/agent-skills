from alembic import context

from agent_skills_mcp.atlas.orm import Base, SearchBase


def is_compared(name: str | None, kind: str, parents: object) -> bool:
    return kind != "table" or name is None or not name.startswith(tuple(SearchBase.metadata.tables))


context.configure(
    connection=context.config.attributes["connection"],
    target_metadata=Base.metadata,
    include_name=is_compared,
    render_as_batch=True,
)
with context.begin_transaction():
    context.run_migrations()
