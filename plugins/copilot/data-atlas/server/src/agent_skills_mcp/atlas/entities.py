from agent_skills_mcp.atlas.ids import IdStore
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.records import EntityId
from agent_skills_mcp.atlas.statements import StatementStore
from agent_skills_mcp.atlas.terms import TermStore
from agent_skills_mcp.atlas.vocabulary import is_built_in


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


class Duplicate(ValueError):
    def __init__(self, entity: EntityId, label: str, description: str) -> None:
        super().__init__(entity, label, description)
        self.entity = entity
        self.label = label
        self.description = description


class Entities:
    def __init__(self, ids: IdStore, statements: StatementStore, terms: TermStore) -> None:
        self.ids = ids
        self.statements = statements
        self.terms = terms

    def check_live(self, entity: str) -> None:
        self.ids.check_entity(entity)
        target = self.terms.read_redirect(entity)
        if target is not None:
            raise Redirected(entity, self.terms.follow_redirects(entity))

    def check_unique(self, label: str | None, description: str | None, besides: set[str]) -> None:
        if label is None or description is None:
            return
        for entity, found in self.terms.list_described(description):
            if entity not in besides and not is_built_in(entity) and normalize(found) == normalize(label):
                raise Duplicate(entity, label, description)

    def is_removed(self, entity: str) -> bool:
        return (
            self.terms.read_label(entity) is None
            and self.terms.read_description(entity) is None
            and not self.terms.list_aliases(entity)
            and not self.statements.has_statements(entity)
        )

    def require_changeable(self, entity: EntityId) -> EntityId:
        self.ids.check_entity(entity)
        target = self.terms.follow_redirects(entity)
        if is_built_in(target):
            raise BuiltIn(target)
        if self.is_removed(target):
            raise RemovedEntity(target)
        return target
