from collections.abc import Sequence
from typing import Literal

from pydantic import Field

from data_atlas.entities import Entities
from data_atlas.log import Log, read_current_time
from data_atlas.mentions import MentionStore
from data_atlas.names import Text
from data_atlas.records import Agent, Body, Claim, Closed, EntityId, EntityValue, Statement
from data_atlas.statements import StatementStore, encode_value
from data_atlas.terms import TermStore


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
    remove_aliases: list[str] = Field(default_factory=list)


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


class UnknownAlias(KeyError):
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
        self, log: Log, statements: StatementStore, terms: TermStore, mentions: MentionStore, entities: Entities
    ) -> None:
        self.log = log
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

    def build_body(self, edit: Create | Update | Terms | Mentions) -> tuple[EntityId, Body]:
        match edit:
            case Create(
                prefix=prefix, label=label, description=description, aliases=aliases, claims=claims, mentions=mentions
            ):
                if label is None and description is None and not aliases and not claims:
                    raise EmptyEntity
                self.terms.check_unique(label, description, set())
                entity = self.log.add_entity(prefix)
                merged = self.merge_claims(entity, claims, [], {})
                return entity, merged.model_copy(
                    update={
                        "label": label,
                        "set_label": label is not None,
                        "description": description,
                        "set_description": description is not None,
                        "aliases_added": sorted({each for each in aliases if each != label}),
                        "mentions_added": sorted(set(mentions)),
                    }
                )
            case Mentions(entity=entity, add=added, remove=dropped, add_aliases=spellings):
                self.entities.check_live(entity)
                held = set(self.mentions.list_annotations(entity))
                names = {*self.terms.list_aliases(entity), self.terms.read_label(entity)}
                return entity, Body(
                    aliases_added=sorted({each for each in spellings if each not in names}),
                    mentions_added=sorted(set(added) - held),
                    mentions_removed=sorted(set(dropped) & held),
                )
            case Update(entity=entity, add=claims, remove=removed):
                self.entities.check_live(entity)
                held = {statement.id: statement for statement in self.statements.list_statements(entity)}
                unknown = [each for each in removed if each not in held]
                if unknown:
                    raise UnknownStatement(entity, unknown)
                return entity, self.merge_claims(entity, claims, removed, held)
            case Terms(entity=entity, label=label, description=description, add_aliases=added, remove_aliases=dropped):
                self.entities.check_live(entity)
                held = set(self.terms.list_aliases(entity))
                unknown = sorted(set(dropped) - held)
                if unknown:
                    raise UnknownAlias(entity, unknown)
                old_label, old_description = self.terms.read_label(entity), self.terms.read_description(entity)
                new_label = old_label if label is None else label
                new_description = old_description if description is None else description
                if (new_label, new_description) != (old_label, old_description):
                    self.terms.check_unique(new_label, new_description, {entity})
                kept = held - set(dropped)
                return entity, Body(
                    label=new_label,
                    set_label=new_label != old_label,
                    description=new_description,
                    set_description=new_description != old_description,
                    aliases_added=sorted({each for each in added if each not in kept and each != new_label}),
                    aliases_removed=sorted(set(dropped)),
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
            self.log.check_entity(claim.property)
            match claim.value:
                case EntityValue(id=value):
                    self.log.check_entity(value)
                case _:
                    pass
            for reference in claim.references:
                self.log.check_reference(reference)
        return [Statement(id=self.log.mint_id("S"), subject=entity, **claim.model_dump()) for claim in claims]
