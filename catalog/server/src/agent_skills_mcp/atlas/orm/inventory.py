from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, UniqueConstraint, and_, column, or_
from sqlalchemy.orm import Mapped, mapped_column

from agent_skills_mcp.atlas.models.inventory import Kind, Reason, State
from agent_skills_mcp.atlas.orm.base import Base, EnumSQLAdapter


class File(Base):
    __tablename__ = "file"
    __table_args__ = (
        ForeignKeyConstraint(
            ["entity", "version"],
            ["version.file", "version.id"],
            name="file_version",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        CheckConstraint(
            or_(
                and_(
                    column("kind", EnumSQLAdapter(Kind)) == Kind.FILE,
                    column("version").is_not(None),
                    column("state").is_not(None),
                    column("state", EnumSQLAdapter(State)).in_(list(State)),
                ),
                and_(
                    column("kind", EnumSQLAdapter(Kind)) == Kind.DIRECTORY,
                    column("version").is_(None),
                    column("reason").is_(None),
                    column("state").is_(None),
                ),
            )
        ),
        {"sqlite_strict": True},
    )

    entity: Mapped[int] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    path: Mapped[str] = mapped_column(unique=True)
    kind: Mapped[Kind] = mapped_column(EnumSQLAdapter(Kind))
    version: Mapped[int | None] = mapped_column()
    reason: Mapped[Reason | None] = mapped_column(EnumSQLAdapter(Reason))
    state: Mapped[State | None] = mapped_column(EnumSQLAdapter(State))


class Version(Base):
    __tablename__ = "version"
    __table_args__ = (
        UniqueConstraint("file", "hash", "is_text"),
        UniqueConstraint("file", "id"),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    file: Mapped[int] = mapped_column(ForeignKey("file.entity", deferrable=True, initially="DEFERRED"))
    hash: Mapped[str] = mapped_column()
    is_text: Mapped[bool] = mapped_column()


class Survey(Base):
    __tablename__ = "survey"

    location: Mapped[str] = mapped_column(primary_key=True)


class Unopened(Base):
    __tablename__ = "unopened"

    location: Mapped[str] = mapped_column(ForeignKey("survey.location"), primary_key=True)
    path: Mapped[str] = mapped_column(primary_key=True)
