from sqlalchemy import Table, column, select, table
from sqlalchemy.dialects import sqlite
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.tables.base import Base


def write_history_triggers(current: Table) -> dict[str, str]:
    """The three triggers that a table with a history table needs, by name. Each one is one line of SQL."""
    quote = sqlite.dialect().identifier_preparer.quote
    facts = [quote(each.name) for each in current.columns if each.name != "revision_id"]
    opened = "(SELECT id FROM revision WHERE open = 0)"
    open_revision = f"INSERT INTO revision (open) SELECT 0 WHERE NOT EXISTS {opened};"
    stamp = f"UPDATE {current.name} SET revision_id = {opened} WHERE rowid = NEW.rowid;"
    keep = (
        f"INSERT INTO {current.name}_history ({', '.join(facts)}, revision_id, ended_by_id) "
        f"SELECT {', '.join(f'OLD.{fact}' for fact in facts)}, OLD.revision_id, id "
        "FROM revision WHERE open = 0 AND id <> OLD.revision_id;"
    )
    differs = " OR ".join(f"OLD.{fact} IS NOT NEW.{fact}" for fact in facts)
    name = f"{current.name}_history"
    return {
        f"{name}_insert": f"CREATE TRIGGER {name}_insert AFTER INSERT ON {current.name} "
        f"BEGIN {open_revision} {stamp} END",
        f"{name}_update": f"CREATE TRIGGER {name}_update AFTER UPDATE ON {current.name} WHEN {differs} "
        f"BEGIN {open_revision} {keep} {stamp} END",
        f"{name}_delete": f"CREATE TRIGGER {name}_delete AFTER DELETE ON {current.name} "
        f"BEGIN {open_revision} {keep} END",
    }


def test_the_triggers_of_a_migrated_database_are_the_ones_that_the_tables_need(session: Session) -> None:
    """
    Arrange: a new database, which ran every migration. Alembic does not compare triggers with the tables.
    Act: read the history triggers of the database.
    Assert: each table with a history table has its three triggers with each of its columns.
    No other table has a history trigger.
    """
    schema = table("sqlite_schema", column("type"), column("name"), column("sql"))

    stored = session.execute(
        select(schema.c.name, schema.c.sql).where(schema.c.type == "trigger", schema.c.name.contains("_history_"))
    ).all()

    assert {name: " ".join(sql.split()) for name, sql in stored} == {
        name: trigger
        for current in Base.metadata.tables.values()
        if f"{current.name}_history" in Base.metadata.tables
        for name, trigger in write_history_triggers(current).items()
    }


def test_only_the_tables_of_knowledge_about_an_entity_have_a_history_table(session: Session) -> None:
    """
    Arrange: a new database, which ran every migration.
    Act: read the names of its history tables.
    Assert: the entities, the aliases and the links of files have one. No other table has one.
    """
    schema = table("sqlite_schema", column("type"), column("name"))

    stored = session.scalars(select(schema.c.name).where(schema.c.type == "table", schema.c.name.endswith("_history")))

    assert sorted(stored) == ["alias_history", "entity_history", "file_link_history"]
