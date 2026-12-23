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


class ClaimChange(Closed):
    add: list[Claim]
    remove: list[str]


class ChosenTerms(Closed):
    label: str | None
    description: str | None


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


def choose_claims(claims: list[Claim], removed: list[str], held: list[Statement]) -> ClaimChange:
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
    kept = {(each.property, encode_value(each.value)): each for each in held if each.id not in dropped}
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
    return ClaimChange(add=added, remove=[each.id for each in held if each.id in dropped])


def build_new_body(edit: Create, statements: list[Statement]) -> Body:
    return Body(
        label=edit.label,
        set_label=edit.label is not None,
        description=edit.description,
        set_description=edit.description is not None,
        aliases_added=sorted({each for each in edit.aliases if each != edit.label}),
        added=statements,
        mentions_added=sorted(set(edit.mentions)),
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
            self.check_edit(edit)
            entity = self.ensure_entity(edit)
            change = self.choose_edit_claims(edit)
            statements = self.write_statements(entity, change.add)
            body = self.build_body(edit, statements, change.remove)
            if has_changes(body):
                self.log.record_change(agent, at, entity, body)
            touched.append(entity)
        return touched

    def check_edit(self, edit: Edits) -> None:
        match edit:
            case Create():
                if edit.label is None and edit.description is None and not edit.aliases and not edit.claims:
                    raise EmptyEntity
                self.entities.check_unique(edit.label, edit.description, set())
            case Update():
                self.entities.check_live(edit.entity)
                held = {each.id for each in self.statements.list_statements(edit.entity)}
                if unknown := [each for each in edit.remove if each not in held]:
                    raise UnknownStatement(edit.entity, unknown)
            case Terms():
                self.entities.check_live(edit.entity)
                chosen = self.choose_terms(edit)
                if (chosen.label, chosen.description) != (
                    self.terms.read_label(edit.entity),
                    self.terms.read_description(edit.entity),
                ):
                    self.entities.check_unique(chosen.label, chosen.description, {edit.entity})
            case Mentions():
                self.entities.check_live(edit.entity)

    def ensure_entity(self, edit: Edits) -> EntityId:
        match edit:
            case Create(prefix=prefix):
                return self.ids.add_entity(prefix)
            case Update(entity=entity) | Terms(entity=entity) | Mentions(entity=entity):
                return entity

    def choose_edit_claims(self, edit: Edits) -> ClaimChange:
        match edit:
            case Create(claims=claims):
                return choose_claims(claims, [], [])
            case Update(entity=entity, add=add, remove=remove):
                return choose_claims(add, remove, self.statements.list_statements(entity))
            case Terms() | Mentions():
                return ClaimChange(add=[], remove=[])

    def check_claims(self, claims: list[Claim]) -> None:
        for claim in claims:
            self.ids.check_entity(claim.property)
            match claim.value:
                case EntityValue(id=value):
                    self.ids.check_entity(value)
                case _:
                    pass
            for reference in claim.references:
                self.ids.check_reference(reference)

    def write_statements(self, entity: EntityId, claims: list[Claim]) -> list[Statement]:
        self.check_claims(claims)
        return [Statement(id=self.ids.mint_id("S"), subject=entity, **claim.model_dump()) for claim in claims]

    def choose_terms(self, edit: Terms) -> ChosenTerms:
        return ChosenTerms(
            label=self.terms.read_label(edit.entity) if edit.label is None else edit.label,
            description=self.terms.read_description(edit.entity) if edit.description is None else edit.description,
        )

    def build_body(self, edit: Edits, statements: list[Statement], removed: list[str]) -> Body:
        match edit:
            case Create():
                return build_new_body(edit, statements)
            case Update():
                return Body(added=statements, removed=removed)
            case Terms():
                return self.build_term_body(edit)
            case Mentions():
                return self.build_mention_body(edit)

    def build_mention_body(self, edit: Mentions) -> Body:
        held = set(self.mentions.list_annotations(edit.entity))
        names = self.terms.list_names(edit.entity)
        return Body(
            aliases_added=sorted({each for each in edit.add_aliases if each not in names}),
            mentions_added=sorted(set(edit.add) - held),
            mentions_removed=sorted(set(edit.remove) & held),
        )

    def build_term_body(self, edit: Terms) -> Body:
        held = self.terms.list_aliases(edit.entity)
        chosen = self.choose_terms(edit)
        return Body(
            label=chosen.label,
            set_label=chosen.label != self.terms.read_label(edit.entity),
            description=chosen.description,
            set_description=chosen.description != self.terms.read_description(edit.entity),
            aliases_added=sorted({each for each in edit.add_aliases if each not in held and each != chosen.label}),
        )
