from __future__ import annotations

from sqlalchemy import ColumnElement, ForeignKey, UniqueConstraint
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, attribute_keyed_dict, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedName, normalize_name
from agent_skills_mcp.atlas.tables.base import entity_id_column
from agent_skills_mcp.atlas.tables.files import File
from agent_skills_mcp.atlas.tables.history import HasHistory
from agent_skills_mcp.atlas.tables.names import Alias, trigram_count_key


class Entity(HasHistory):
    """A thing that the files name. `key` is the normalized label."""

    __tablename__ = "entity"
    __table_args__ = (UniqueConstraint("key", "description_key"),)

    id: Mapped[EntityId] = mapped_column(entity_id_column, primary_key=True)
    label: Mapped[str] = mapped_column()
    key: Mapped[NormalizedName] = mapped_column(trigram_count_key(), index=True)
    description: Mapped[str] = mapped_column()
    description_key: Mapped[NormalizedName] = mapped_column()
    merged_into_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    merged_into: Mapped[Entity | None] = relationship(remote_side="Entity.id", lazy="joined", join_depth=1)
    also_known_as: Mapped[dict[str, Alias]] = relationship(
        collection_class=attribute_keyed_dict("text"), cascade="all, delete-orphan", lazy="selectin"
    )
    file_links: Mapped[list[FileLink]] = relationship(
        back_populates="entity", cascade="all, delete-orphan", lazy="selectin"
    )

    def __init__(self, label: str, description: str) -> None:
        self.label = label
        self.key = normalize_name(label)
        self.description = description
        self.description_key = normalize_name(description)

    @property
    def aliases(self) -> list[str]:
        return sorted(self.also_known_as)

    @property
    def names(self) -> list[str]:
        return [self.label, *self.aliases]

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

    @property
    def redirect_target(self) -> Entity:
        """The entity that this id redirects to."""
        return self.merged_into or self

    def add_alias(self, text: str) -> None:
        if text not in self.names:
            self.also_known_as[text] = Alias(text)

    def relabel(self, label: str) -> None:
        """The label before this one becomes an alias."""
        earlier = self.label
        self.label = label
        self.key = normalize_name(label)
        self.also_known_as.pop(label, None)
        self.add_alias(earlier)

    def describe(self, description: str) -> None:
        self.description = description
        self.description_key = normalize_name(description)

    def merge_into(self, kept: Entity) -> None:
        """Give the names and the files to the kept entity, and redirect this id to it."""
        for name in self.names:
            kept.add_alias(name)
        self.also_known_as.clear()
        for link in list(self.file_links):
            link.entity = kept
        self.merged_into = kept


class FileLink(HasHistory):
    """The link of a file of the inventory to an entity."""

    __tablename__ = "file_link"

    file_id: Mapped[int] = mapped_column(ForeignKey("file.id"), primary_key=True)
    entity_id: Mapped[EntityId] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    file: Mapped[File] = relationship(lazy="joined", innerjoin=True)
    entity: Mapped[Entity] = relationship(back_populates="file_links")
