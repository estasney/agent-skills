from dataclasses import asdict, dataclass
from typing import assert_never

from sqlalchemy import delete, insert, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.tables.entities import Entity, FileLink
from agent_skills_mcp.atlas.tables.names import Alias


@dataclass(frozen=True)
class Relabel:
    """A new label. No other entity has it with the description of this entity."""

    label: str
    normalized_label: NormalizedName


@dataclass(frozen=True)
class Describe:
    """A new description. No other entity has it with the label of this entity."""

    description: str
    normalized_description: NormalizedName


@dataclass(frozen=True)
class NewAlias:
    text: str
    normalized_text: NormalizedName


@dataclass(frozen=True)
class AddAliases:
    """Names that are not the label of the entity."""

    aliases: list[NewAlias]


@dataclass(frozen=True)
class LinkFiles:
    """Files of the inventory that no entity has."""

    file_ids: list[int]


@dataclass(frozen=True)
class UnlinkFiles:
    """Files that the entity has."""

    file_ids: list[int]


type VerifiedChange = Relabel | Describe | AddAliases | LinkFiles | UnlinkFiles


def store_change(session: Session, entity_id: EntityId, change: VerifiedChange) -> None:
    """
    Write one change of an entity.
    The triggers of the database make the earlier label an alias and index each new name.
    """
    match change:
        case Relabel() | Describe():
            session.execute(update(Entity).where(Entity.id == entity_id).values(asdict(change)))
        case AddAliases(aliases=[]) | LinkFiles(file_ids=[]):
            pass  # The entity has each of them already. SQLAlchemy refuses an empty list of rows.
        case AddAliases(aliases=aliases):
            session.execute(
                sqlite_insert(Alias).on_conflict_do_nothing(),
                [{"entity_id": entity_id, **asdict(alias)} for alias in aliases],
            )
        case LinkFiles(file_ids=file_ids):
            session.execute(insert(FileLink), [{"entity_id": entity_id, "file_id": file_id} for file_id in file_ids])
        case UnlinkFiles(file_ids=file_ids):
            session.execute(delete(FileLink).where(FileLink.file_id.in_(file_ids)))
        case _ as never:
            assert_never(never)
