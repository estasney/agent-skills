from datetime import datetime

from agent_skills_mcp.atlas.editing import Editor, Terms
from agent_skills_mcp.atlas.entities import Entities
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.records import EntityId, ItemId, build_worker_agent
from agent_skills_mcp.atlas.terms import TermStore


class NothingToEdit(ValueError):
    pass


class PathNamed(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


def check_revision(label: Text | None, description: Text | None, aliases: list[Text] | None) -> None:
    if label is None and description is None and not aliases:
        raise NothingToEdit


class Corrector:
    def __init__(self, terms: TermStore, entities: Entities, places: Places, editor: Editor) -> None:
        self.terms = terms
        self.entities = entities
        self.places = places
        self.editor = editor

    def build_revision(
        self, entity: EntityId, label: Text | None, description: Text | None, aliases: list[Text] | None
    ) -> Terms:
        before = self.terms.read_label(entity)
        outdated = [before] if before is not None and label is not None and label != before else []
        return Terms(entity=entity, label=label, description=description, add_aliases=[*(aliases or []), *outdated])

    def edit(
        self,
        entity: ItemId,
        label: Text | None,
        description: Text | None,
        aliases: list[Text] | None,
        now: datetime,
    ) -> None:
        target = self.entities.require_changeable(entity)
        if self.places.is_inventoried(target) and not (label is None and description is None):
            raise PathNamed(target)
        self.editor.apply(build_worker_agent(), [self.build_revision(target, label, description, aliases)], now)
