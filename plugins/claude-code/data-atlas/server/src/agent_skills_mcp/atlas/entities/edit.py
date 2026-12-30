from dataclasses import asdict, dataclass
from typing import assert_never

from sqlalchemy import bindparam, delete, text, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.tables.base import entity_id_column
from agent_skills_mcp.atlas.tables.entities import Entity, FileLink


@dataclass(frozen=True)
class NewLabel:
    """No other entity has this label with the description of this entity."""

    label: str
    normalized_label: NormalizedName


@dataclass(frozen=True)
class NewDescription:
    """No other entity has this description with the label of this entity."""

    description: str
    normalized_description: NormalizedName


@dataclass(frozen=True)
class NewAlias:
    text: str
    normalized_text: NormalizedName


@dataclass(frozen=True)
class NewAliases:
    aliases: list[NewAlias]


@dataclass(frozen=True)
class NewFileLinks:
    """No other entity has these files."""

    file_ids: list[int]


@dataclass(frozen=True)
class RemovedFileLinks:
    """The entity has these files."""

    file_ids: list[int]


type VerifiedChange = NewLabel | NewDescription | NewAliases | NewFileLinks | RemovedFileLinks


def store_change(session: Session, entity_id: EntityId, change: VerifiedChange) -> None:
    """
    A name or a link that the entity has already changes nothing.
    The triggers make the earlier label an alias and index each new name.
    """
    match change:
        case NewLabel() | NewDescription():
            session.execute(update(Entity).where(Entity.id == entity_id).values(asdict(change)))
        case NewAliases(aliases=aliases):
            session.execute(
                text("""
                    INSERT INTO alias (entity_id, text, normalized_text)
                    SELECT :entity_id, :text, :normalized_text
                    WHERE :text IS NOT (SELECT label FROM entity WHERE id = :entity_id)
                    ON CONFLICT DO NOTHING
                """).bindparams(bindparam("entity_id", type_=entity_id_column)),
                [{"entity_id": entity_id, **asdict(alias)} for alias in aliases],
            )
        case NewFileLinks(file_ids=file_ids):
            session.execute(
                sqlite_insert(FileLink).on_conflict_do_nothing(),
                [{"entity_id": entity_id, "file_id": file_id} for file_id in file_ids],
            )
        case RemovedFileLinks(file_ids=file_ids):
            session.execute(delete(FileLink).where(FileLink.file_id.in_(file_ids)))
        case _ as never:
            assert_never(never)
