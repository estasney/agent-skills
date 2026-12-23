from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from pydantic import Field
from sqlalchemy import Connection

from agent_skills_mcp.atlas.entities import check_live, check_unique
from agent_skills_mcp.atlas.ids import add_entity, check_entity, check_reference, mint_id
from agent_skills_mcp.atlas.log import record_change
from agent_skills_mcp.atlas.mentions import list_annotations
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.records import Agent, Body, Claim, Closed, EntityId, EntityValue, Statement
from agent_skills_mcp.atlas.statements import encode_value, list_statements
from agent_skills_mcp.atlas.terms import list_aliases, list_names, read_description, read_label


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


def apply_edits(connection: Connection, agent: Agent, edits: Sequence[Edits], now: datetime) -> list[EntityId]:
    touched: list[EntityId] = []
    for edit in edits:
        check_edit(connection, edit)
        entity = ensure_entity(connection, edit)
        change = choose_edit_claims(connection, edit)
        statements = write_statements(connection, entity, change.add)
        body = build_body(connection, edit, statements, change.remove)
        if has_changes(body):
            record_change(connection, agent, now, entity, body)
        touched.append(entity)
    return touched


def check_edit(connection: Connection, edit: Edits) -> None:
    match edit:
        case Create():
            if edit.label is None and edit.description is None and not edit.aliases and not edit.claims:
                raise EmptyEntity
            check_unique(connection, edit.label, edit.description, set())
        case Update():
            check_live(connection, edit.entity)
            held = {each.id for each in list_statements(connection, edit.entity)}
            if unknown := [each for each in edit.remove if each not in held]:
                raise UnknownStatement(edit.entity, unknown)
        case Terms():
            check_live(connection, edit.entity)
            chosen = choose_terms(connection, edit)
            if (chosen.label, chosen.description) != (
                read_label(connection, edit.entity),
                read_description(connection, edit.entity),
            ):
                check_unique(connection, chosen.label, chosen.description, {edit.entity})
        case Mentions():
            check_live(connection, edit.entity)


def ensure_entity(connection: Connection, edit: Edits) -> EntityId:
    match edit:
        case Create(prefix=prefix):
            return add_entity(connection, prefix)
        case Update(entity=entity) | Terms(entity=entity) | Mentions(entity=entity):
            return entity


def choose_edit_claims(connection: Connection, edit: Edits) -> ClaimChange:
    match edit:
        case Create(claims=claims):
            return choose_claims(claims, [], [])
        case Update(entity=entity, add=add, remove=remove):
            return choose_claims(add, remove, list_statements(connection, entity))
        case Terms() | Mentions():
            return ClaimChange(add=[], remove=[])


def check_claims(connection: Connection, claims: list[Claim]) -> None:
    for claim in claims:
        check_entity(connection, claim.property)
        match claim.value:
            case EntityValue(id=value):
                check_entity(connection, value)
            case _:
                pass
        for reference in claim.references:
            check_reference(connection, reference)


def write_statements(connection: Connection, entity: EntityId, claims: list[Claim]) -> list[Statement]:
    check_claims(connection, claims)
    return [Statement(id=mint_id(connection, "S"), subject=entity, **claim.model_dump()) for claim in claims]


def choose_terms(connection: Connection, edit: Terms) -> ChosenTerms:
    return ChosenTerms(
        label=read_label(connection, edit.entity) if edit.label is None else edit.label,
        description=read_description(connection, edit.entity) if edit.description is None else edit.description,
    )


def build_body(connection: Connection, edit: Edits, statements: list[Statement], removed: list[str]) -> Body:
    match edit:
        case Create():
            return build_new_body(edit, statements)
        case Update():
            return Body(added=statements, removed=removed)
        case Terms():
            return build_term_body(connection, edit)
        case Mentions():
            return build_mention_body(connection, edit)


def build_mention_body(connection: Connection, edit: Mentions) -> Body:
    held = set(list_annotations(connection, edit.entity))
    names = list_names(connection, edit.entity)
    return Body(
        aliases_added=sorted({each for each in edit.add_aliases if each not in names}),
        mentions_added=sorted(set(edit.add) - held),
        mentions_removed=sorted(set(edit.remove) & held),
    )


def build_term_body(connection: Connection, edit: Terms) -> Body:
    held = list_aliases(connection, edit.entity)
    chosen = choose_terms(connection, edit)
    return Body(
        label=chosen.label,
        set_label=chosen.label != read_label(connection, edit.entity),
        description=chosen.description,
        set_description=chosen.description != read_description(connection, edit.entity),
        aliases_added=sorted({each for each in edit.add_aliases if each not in held and each != chosen.label}),
    )
