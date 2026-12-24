from datetime import datetime

from sqlalchemy import DDL, ForeignKey, Index, event
from sqlalchemy.orm import Mapped, mapped_column

from agent_skills_mcp.atlas.models import changes
from agent_skills_mcp.atlas.orm.base import Base, JSONSQLAdapter


class Change(Base):
    __tablename__ = "change"
    __table_args__ = (
        Index("change_entity", "entity"),
        {"sqlite_strict": True, "sqlite_autoincrement": True},
    )

    number: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[int] = mapped_column(ForeignKey("entity.id"))
    agent: Mapped[changes.Agent] = mapped_column(JSONSQLAdapter(changes.Agent))
    at: Mapped[datetime] = mapped_column()
    body: Mapped[changes.Body] = mapped_column(JSONSQLAdapter(changes.Body))


class Setting(Base):
    __tablename__ = "setting"

    name: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str] = mapped_column()


for statement in (
    "CREATE TRIGGER change_kept BEFORE UPDATE ON change "
    "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END",
    "CREATE TRIGGER change_never_removed BEFORE DELETE ON change "
    "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END",
):
    event.listen(Change.__table__, "after_create", DDL(statement))
