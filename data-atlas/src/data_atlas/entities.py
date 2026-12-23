from data_atlas.log import Log
from data_atlas.records import EntityId
from data_atlas.statements import StatementStore
from data_atlas.terms import TermStore
from data_atlas.vocabulary import built_in


class Redirected(KeyError):
    def __init__(self, entity: EntityId, target: EntityId) -> None:
        super().__init__(entity, target)
        self.entity = entity
        self.target = target


class BuiltIn(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


class RemovedEntity(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


class Entities:
    def __init__(self, log: Log, statements: StatementStore, terms: TermStore) -> None:
        self.log = log
        self.statements = statements
        self.terms = terms

    def live(self, entity: str) -> None:
        self.log.known(entity)
        target = self.terms.redirect(entity)
        if target is not None:
            raise Redirected(entity, self.terms.target(entity))

    def matchable(self, entity: str) -> None:
        self.live(entity)
        if built_in(entity):
            raise BuiltIn(entity)

    def removed(self, entity: str) -> bool:
        return (
            self.terms.label(entity) is None
            and self.terms.description(entity) is None
            and not self.terms.aliases(entity)
            and not self.statements.has_statements(entity)
        )

    def changeable(self, entity: EntityId) -> EntityId:
        self.log.known(entity)
        target = self.terms.target(entity)
        if built_in(target):
            raise BuiltIn(target)
        if self.removed(target):
            raise RemovedEntity(target)
        return target
