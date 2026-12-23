from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.drafting import apply_edits
from agent_skills_mcp.atlas.editing import Terms
from agent_skills_mcp.atlas.entities import require_changeable
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.places import is_inventoried
from agent_skills_mcp.atlas.records import EntityId, ItemId, build_worker_agent
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.terms import read_labels


class NothingToEdit(ValueError):
    pass


class PathNamed(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


def check_revision(label: Text | None, description: Text | None, aliases: list[Text] | None) -> None:
    if label is None and description is None and not aliases:
        raise NothingToEdit


def build_revision(
    connection: Connection, entity: EntityId, label: Text | None, description: Text | None, aliases: list[Text] | None
) -> Terms:
    before = read_labels(connection, [entity]).get(entity)
    outdated = [before] if before is not None and label is not None and label != before else []
    return Terms(entity=entity, label=label, description=description, add_aliases=[*(aliases or []), *outdated])


def revise_entity(
    connection: Connection,
    entity: ItemId,
    label: Text | None,
    description: Text | None,
    aliases: list[Text] | None,
    now: datetime,
) -> None:
    target = require_changeable(connection, entity)
    if is_inventoried(list_statements(connection, [target])[target]) and not (label is None and description is None):
        raise PathNamed(target)
    apply_edits(
        connection, build_worker_agent(), [build_revision(connection, target, label, description, aliases)], now
    )
