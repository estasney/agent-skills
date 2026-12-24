from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, and_, column, or_
from sqlalchemy.orm import Mapped, mapped_column

from agent_skills_mcp.atlas.models.extraction import Stage
from agent_skills_mcp.atlas.orm.base import Base, EnumSQLAdapter


class Chunk(Base):
    __tablename__ = "chunk"
    __table_args__ = (
        UniqueConstraint("version", "start"),
        CheckConstraint(column("stage", EnumSQLAdapter(Stage)).in_(list(Stage))),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(ForeignKey("version.id"))
    start: Mapped[int] = mapped_column()
    stop: Mapped[int] = mapped_column()
    stage: Mapped[Stage] = mapped_column(EnumSQLAdapter(Stage))


class Lease(Base):
    __tablename__ = "lease"
    __table_args__ = (Index("lease_chunk", "chunk", "held_until"), {"sqlite_strict": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    chunk: Mapped[int] = mapped_column(ForeignKey("chunk.id"))
    held_until: Mapped[float] = mapped_column()


class Item(Base):
    __tablename__ = "item"
    __table_args__ = (
        UniqueConstraint("chunk", "name"),
        Index("item_entity", "entity"),
        CheckConstraint(
            or_(
                and_(column("committed") == 0, column("entity").is_(None), column("decided_in").is_(None)),
                and_(column("committed") == 1, column("entity").is_(None), column("decided_in").is_(None)),
                and_(column("committed") == 1, column("entity").is_not(None), column("decided_in").is_not(None)),
            )
        ),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    chunk: Mapped[int] = mapped_column(ForeignKey("chunk.id"))
    lease: Mapped[int] = mapped_column(ForeignKey("lease.id"))
    name: Mapped[str] = mapped_column()
    committed: Mapped[bool] = mapped_column()
    entity: Mapped[int | None] = mapped_column(ForeignKey("entity.id"))
    decided_in: Mapped[int | None] = mapped_column(ForeignKey("lease.id"))


class Mention(Base):
    __tablename__ = "mention"
    __table_args__ = (UniqueConstraint("item", "start", "stop"), {"sqlite_strict": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    item: Mapped[int] = mapped_column(ForeignKey("item.id"))
    lease: Mapped[int] = mapped_column(ForeignKey("lease.id"))
    start: Mapped[int] = mapped_column()
    stop: Mapped[int] = mapped_column()
    line: Mapped[int] = mapped_column()
    quote: Mapped[str] = mapped_column()
