from data_atlas.editing import Editor, Terms
from data_atlas.entities import Entities
from data_atlas.names import Text
from data_atlas.places import Places
from data_atlas.records import EntityId, ItemId, build_worker_agent
from data_atlas.terms import TermStore


class NothingToEdit(ValueError):
    pass


class PathNamed(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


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

    def edit(self, entity: ItemId, label: Text | None, description: Text | None, aliases: list[Text] | None) -> None:
        target = self.entities.require_changeable(entity)
        if self.places.is_inventoried(target) and not (label is None and description is None):
            raise PathNamed(target)
        self.editor.apply(build_worker_agent(), [self.build_revision(target, label, description, aliases)])
