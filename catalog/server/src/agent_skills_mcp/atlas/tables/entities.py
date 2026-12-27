from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import ColumnElement, ForeignKey, UniqueConstraint
from sqlalchemy.ext.hybrid import hybrid_method, hybrid_property
from sqlalchemy.orm import Mapped, attribute_keyed_dict, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import normalize_name
from agent_skills_mcp.atlas.tables.base import entity_id_column
from agent_skills_mcp.atlas.tables.history import HasHistory
from agent_skills_mcp.atlas.tables.names import Alias, normalized_name_key


class Entity(HasHistory):
    """
    A thing that the files name. It has one label, a description and a set of aliases.
    `key` is the normalized label and `description_key` is the normalized description.
    No two entities have the same pair.
    A merged entity has no aliases: its id redirects to the entity that it was merged into.
    """

    __tablename__ = "entity"
    __table_args__ = (UniqueConstraint("key", "description_key"),)

    id: Mapped[EntityId] = mapped_column(entity_id_column, primary_key=True)
    label: Mapped[str] = mapped_column()
    key: Mapped[str] = mapped_column(normalized_name_key(), index=True)
    description: Mapped[str] = mapped_column()
    description_key: Mapped[str] = mapped_column()
    merged_into_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    merged_into: Mapped[Entity | None] = relationship(remote_side="Entity.id", lazy="joined", join_depth=1)
    also_known_as: Mapped[dict[str, Alias]] = relationship(
        collection_class=attribute_keyed_dict("text"), cascade="all, delete-orphan", lazy="selectin"
    )
    files: Mapped[list[File]] = relationship(back_populates="entity", lazy="selectin")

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

    @hybrid_property
    def is_merged(self) -> bool:
        return self.merged_into_id is not None

    @is_merged.inplace.expression
    @classmethod
    def is_merged_in_sql(cls) -> ColumnElement[bool]:
        return cls.merged_into_id.is_not(None)

    @property
    def redirect_target(self) -> Entity:
        """The entity that this id redirects to. An entity that is not merged is its own target."""
        return self.merged_into or self

    def add_alias(self, text: str) -> None:
        """A name that the entity has stays as it is."""
        if text not in self.names:
            self.also_known_as[text] = Alias(text)

    def relabel(self, label: str) -> None:
        """The label before this one becomes an alias. An alias that becomes the label is not an alias after that."""
        earlier = self.label
        self.label = label
        self.key = normalize_name(label)
        self.also_known_as.pop(label, None)
        self.add_alias(earlier)

    def describe(self, description: str) -> None:
        self.description = description
        self.description_key = normalize_name(description)

    def merge_into(self, kept: Entity) -> None:
        """Give the names and the files to the kept entity. This id redirects to it from now on."""
        for name in self.names:
            kept.add_alias(name)
        self.also_known_as.clear()
        for file in list(self.files):
            file.entity = kept
        self.merged_into = kept


class File(HasHistory):
    """A file in the inventory, as the last survey of its location found it. An entity can have it as a linked file."""

    __tablename__ = "file"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(unique=True)
    hash: Mapped[str] = mapped_column()
    listed: Mapped[bool] = mapped_column()
    entity_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    entity: Mapped[Entity | None] = relationship(back_populates="files")

    @hybrid_method
    def is_inside(self, folder: Path) -> bool:
        return folder in Path(self.path).parents

    @is_inside.inplace.expression
    @classmethod
    def is_inside_in_sql(cls, folder: Path) -> ColumnElement[bool]:
        return cls.path.startswith(f"{folder}{os.sep}", autoescape=True)
