from __future__ import annotations

from sqlalchemy import ColumnElement, ForeignKey, Index, func, text
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.tables.base import entity_id_column
from agent_skills_mcp.atlas.tables.files import File
from agent_skills_mcp.atlas.tables.history import HasHistory
from agent_skills_mcp.atlas.tables.names import Alias


class Entity(HasHistory):
    """
    A thing that the files name.
    No two entities that are not merged have the same normalized label and the same normalized description.
    """

    __tablename__ = "entity"
    __table_args__ = (
        Index(
            "uq_entity_normalized_label_normalized_description",
            "normalized_label",
            "normalized_description",
            unique=True,
            sqlite_where=text("merged_into_id IS NULL"),
        ),
    )

    id: Mapped[EntityId] = mapped_column(entity_id_column, primary_key=True)
    label: Mapped[str] = mapped_column()
    normalized_label: Mapped[NormalizedName] = mapped_column(
        ForeignKey("trigram_count.key", deferrable=True, initially="DEFERRED"), index=True
    )
    description: Mapped[str] = mapped_column()
    normalized_description: Mapped[NormalizedName] = mapped_column()
    merged_into_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    merged_into: Mapped[Entity | None] = relationship(remote_side="Entity.id", lazy="joined", join_depth=1)
    also_known_as: Mapped[list[Alias]] = relationship(order_by="Alias.text", lazy="selectin", viewonly=True)
    file_links: Mapped[list[FileLink]] = relationship(order_by="FileLink.file_id", lazy="selectin", viewonly=True)

    @property
    def aliases(self) -> list[str]:
        return [alias.text for alias in self.also_known_as]

    @property
    def files(self) -> list[File]:
        return [link.file for link in self.file_links]

    @hybrid_property
    def is_merged(self) -> bool:
        return self.merged_into_id is not None

    @is_merged.inplace.expression
    @classmethod
    def is_merged_in_sql(cls) -> ColumnElement[bool]:
        return cls.merged_into_id.is_not(None)

    @hybrid_property
    def redirect_target_id(self) -> EntityId:
        """The id of the entity that this id redirects to. An id that is not merged redirects to itself."""
        return self.id if self.merged_into_id is None else self.merged_into_id

    @redirect_target_id.inplace.expression
    @classmethod
    def redirect_target_id_in_sql(cls) -> ColumnElement[EntityId]:
        return func.coalesce(cls.merged_into_id, cls.id)

    @property
    def redirect_target(self) -> Entity:
        """The entity that this id redirects to."""
        return self if self.merged_into is None else self.merged_into


class FileLink(HasHistory):
    """The link of a file of the inventory to an entity."""

    __tablename__ = "file_link"

    file_id: Mapped[int] = mapped_column(ForeignKey("file.id"), primary_key=True)
    entity_id: Mapped[EntityId] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    file: Mapped[File] = relationship(lazy="joined", innerjoin=True)
