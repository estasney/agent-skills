import uuid

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, insert

from agent_skills_mcp.atlas import orm


def migrate_database(engine: Engine, base: str) -> None:
    config = Config()
    config.set_main_option("script_location", "agent_skills_mcp.atlas.database:migrations")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        if MigrationContext.configure(connection).get_current_revision() is None:
            orm.Base.metadata.create_all(connection)
            command.stamp(config, "head")
            connection.execute(insert(orm.Setting).values(name="base", value=f"{base}{uuid.uuid4()}:"))
        else:
            command.upgrade(config, "head")
