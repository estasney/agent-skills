from collections.abc import Sequence
from typing import Literal

from pydantic import Field

from agent_skills_mcp.atlas.entities import Entities
from agent_skills_mcp.atlas.ids import IdStore
from agent_skills_mcp.atlas.log import Log, read_current_time
from agent_skills_mcp.atlas.mentions import MentionStore
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.records import Agent, Body, Claim, Closed, EntityId, EntityValue, Statement
from agent_skills_mcp.atlas.statements import StatementStore, encode_value
from agent_skills_mcp.atlas.terms import TermStore


class Create(Closed):
    prefix: Literal["P", "Q"] = "Q"
    label: str | None = None
    description: Text | None = None
    aliases: list[Text] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    mentions: list[int] = Field(default_factory=list)


class Terms(Closed):
    entity: EntityId
    label: Text | None = None
    description: Text | None = None
    add_aliases: list[Text] = Field(default_factory=list)


class Update(Closed):
    entity: EntityId
    add: list[Claim] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)


class Mentions(Closed):
    entity: EntityId
    add: list[int] = Field(default_factory=list)
    remove: list[int] = Field(default_factory=list)
    add_aliases: list[Text] = Field(default_factory=list)


type Edits = Create | Update | Terms | Mentions


class EmptyEntity(ValueError):
    pass


class UnknownStatement(KeyError):
    def __init__(self, entity: EntityId, unknown: list[str]) -> None:
        super().__init__(entity, unknown)
        self.entity = entity
        self.unknown = unknown


def has_changes(body: Body) -> bool:
    return any(
        (
            body.set_label,
            body.set_description,
            body.aliases_added,
            body.aliases_removed,
            body.redirect,
            body.added,
            body.removed,
            body.mentions_added,
            body.mentions_removed,
        )
    )


class Editor:
    def __init__(
        self,
        log: Log,
        ids: IdStore,
        statements: StatementStore,
        terms: TermStore,
        mentions: MentionStore,
        entities: Entities,
    ) -> None:
        self.log = log
        self.ids = ids
        self.statements = statements
        self.terms = terms
        self.mentions = mentions
        self.entities = entities

    def apply(self, agent: Agent, edits: Sequence[Edits]) -> list[EntityId]:
        at = read_current_time()
        touched: list[EntityId] = []
        for edit in edits:
            entity, body = self.build_body(edit)
            if has_changes(body):
                self.log.record_change(agent, at, entity, body)
            touched.append(entity)
        return touched

    def build_body(self, edit: Edits) -> tuple[EntityId, Body]:
        match edit:
            case Create():
                return self.create_entity(edit)
            case Mentions(entity=entity):
                return entity, self.build_mention_body(edit)
            case Update(entity=entity):
                return entity, self.build_statement_body(edit)
            case Terms(entity=entity):
                return entity, self.build_term_body(edit)

    def create_entity(self, edit: Create) -> tuple[EntityId, Body]:
        if edit.label is None and edit.description is None and not edit.aliases and not edit.claims:
            raise EmptyEntity
        self.terms.check_unique(edit.label, edit.description, set())
        entity = self.ids.add_entity(edit.prefix)
        return entity, self.merge_claims(entity, edit.claims, [], {}).model_copy(
            update={
                "label": edit.label,
                "set_label": edit.label is not None,
                "description": edit.description,
                "set_description": edit.description is not None,
                "aliases_added": sorted({each for each in edit.aliases if each != edit.label}),
                "mentions_added": sorted(set(edit.mentions)),
            }
        )

    def build_mention_body(self, edit: Mentions) -> Body:
        self.entities.check_live(edit.entity)
        held = set(self.mentions.list_annotations(edit.entity))
        names = {*self.terms.list_aliases(edit.entity), self.terms.read_label(edit.entity)}
        return Body(
            aliases_added=sorted({each for each in edit.add_aliases if each not in names}),
            mentions_added=sorted(set(edit.add) - held),
            mentions_removed=sorted(set(edit.remove) & held),
        )

    def build_statement_body(self, edit: Update) -> Body:
        self.entities.check_live(edit.entity)
        held = {statement.id: statement for statement in self.statements.list_statements(edit.entity)}
        if unknown := [each for each in edit.remove if each not in held]:
            raise UnknownStatement(edit.entity, unknown)
        return self.merge_claims(edit.entity, edit.add, edit.remove, held)

    def build_term_body(self, edit: Terms) -> Body:
        self.entities.check_live(edit.entity)
        held = self.terms.list_aliases(edit.entity)
        old_label, old_description = self.terms.read_label(edit.entity), self.terms.read_description(edit.entity)
        new_label = old_label if edit.label is None else edit.label
        new_description = old_description if edit.description is None else edit.description
        if (new_label, new_description) != (old_label, old_description):
            self.terms.check_unique(new_label, new_description, {edit.entity})
        return Body(
            label=new_label,
            set_label=new_label != old_label,
            description=new_description,
            set_description=new_description != old_description,
            aliases_added=sorted({each for each in edit.add_aliases if each not in held and each != new_label}),
        )

    def merge_claims(
        self, entity: EntityId, claims: list[Claim], removed: list[str], held: dict[str, Statement]
    ) -> Body:
        dropped = set(removed)
        pending: dict[tuple[str, tuple[str, str]], Claim] = {}
        for claim in claims:
            key = (claim.property, encode_value(claim.value))
            earlier = pending.get(key)
            pending[key] = (
                claim
                if earlier is None
                else earlier.model_copy(update={"references": earlier.references | claim.references})
            )
        kept = {(each.property, encode_value(each.value)): each for key, each in held.items() if key not in dropped}
        added: list[Claim] = []
        for key, claim in pending.items():
            match kept.get(key):
                case Statement(references=references) if claim.references <= references:
                    continue
                case Statement(id=old, references=references):
                    dropped.add(old)
                    added.append(claim.model_copy(update={"references": references | claim.references}))
                case _:
                    added.append(claim)
        return Body(added=self.create_statements(entity, added), removed=[each for each in held if each in dropped])

    def create_statements(self, entity: EntityId, claims: list[Claim]) -> list[Statement]:
        for claim in claims:
            self.ids.check_entity(claim.property)
            match claim.value:
                case EntityValue(id=value):
                    self.ids.check_entity(value)
                case _:
                    pass
            for reference in claim.references:
                self.ids.check_reference(reference)
        return [Statement(id=self.ids.mint_id("S"), subject=entity, **claim.model_dump()) for claim in claims]
