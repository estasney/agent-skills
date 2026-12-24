from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection

from agent_skills_mcp.atlas.editing import (
    Create,
    Edits,
    EmptyEntity,
    Mentions,
    Terms,
    UnknownStatement,
    Update,
    build_body,
    build_statements,
    choose_edit_claims,
    choose_terms,
    has_changes,
    list_edit_claims,
    list_edited,
)
from agent_skills_mcp.atlas.entities import NameOwners, Redirected, check_unique, find_name_owners, move_name
from agent_skills_mcp.atlas.holding import Holding, build_empty_holding, change_holding, read_holdings
from agent_skills_mcp.atlas.ids import (
    UnknownEntity,
    UnknownReference,
    add_entities,
    find_known_entities,
    find_known_references,
    list_claim_entities,
    read_counters,
    save_counters,
    take_id,
)
from agent_skills_mcp.atlas.log import record_changes
from agent_skills_mcp.atlas.places import get_inventory_path
from agent_skills_mcp.atlas.records import Agent, Body, Claim, EntityId
from agent_skills_mcp.atlas.terms import follow_redirects


@dataclass
class Draft:
    known: set[EntityId]
    targets: dict[EntityId, EntityId]
    references: set[str]
    holdings: dict[EntityId, Holding]
    owners: NameOwners
    counters: dict[str, int]
    created: list[EntityId]
    bodies: list[tuple[EntityId, Body]]


def apply_edits(connection: Connection, agent: Agent, edits: Sequence[Edits], now: datetime) -> list[EntityId]:
    draft = read_draft(connection, edits)
    touched = [apply_edit(draft, edit) for edit in edits]
    save_draft(connection, draft, agent, now)
    return touched


def read_draft(connection: Connection, edits: Sequence[Edits]) -> Draft:
    edited = list_edited(edits)
    claims = [claim for each in edits for claim in list_edit_claims(each)]
    holdings = read_holdings(connection, edited)
    return Draft(
        known=find_known_entities(
            connection, {*edited, *(entity for claim in claims for entity in list_claim_entities(claim))}
        ),
        targets=follow_redirects(connection, edited),
        references=find_known_references(
            connection,
            {
                *(each for claim in claims for each in claim.references),
                *(each for held in holdings.values() for statement in held.statements for each in statement.references),
            },
        ),
        holdings=holdings,
        owners=read_name_owners(connection, edits, holdings),
        counters=read_counters(connection),
        created=[],
        bodies=[],
    )


def list_edit_terms(edit: Edits, holdings: dict[EntityId, Holding]) -> list[Create | Terms | Holding]:
    match edit:
        case Create():
            return [edit]
        case Terms(entity=entity):
            return [edit, holdings[entity]]
        case Update() | Mentions():
            return []


def read_name_owners(connection: Connection, edits: Sequence[Edits], holdings: dict[EntityId, Holding]) -> NameOwners:
    terms = [found for each in edits for found in list_edit_terms(each, holdings)]
    return find_name_owners(
        connection,
        {each.label for each in terms if each.label is not None},
        {each.description for each in terms if each.description is not None},
    )


def apply_edit(draft: Draft, edit: Edits) -> EntityId:
    check_edit(draft, edit)
    entity = ensure_entity(draft, edit)
    holding = draft.holdings[entity]
    change = choose_edit_claims(edit, holding)
    check_claims(draft, change.add)
    body = build_body(edit, holding, build_statements(draft.counters, entity, change.add), change.remove)
    if has_changes(body):
        draft.bodies.append((entity, body))
        draft.holdings[entity] = change_holding(holding, body)
        move_name(draft.owners, holding, draft.holdings[entity])
    return entity


def check_edit(draft: Draft, edit: Edits) -> None:
    match edit:
        case Create():
            if edit.label is None and edit.description is None and not edit.aliases and not edit.claims:
                raise EmptyEntity
            path = get_inventory_path(edit.label, edit.claims)
            check_unique(draft.owners, edit.label, edit.description, path=path, besides=set())
        case Update():
            check_live(draft, edit.entity)
            held = {each.id for each in draft.holdings[edit.entity].statements}
            if unknown := [each for each in edit.remove if each not in held]:
                raise UnknownStatement(edit.entity, unknown)
        case Terms():
            check_live(draft, edit.entity)
            holding = draft.holdings[edit.entity]
            chosen = choose_terms(edit, holding)
            if (chosen.label, chosen.description) != (holding.label, holding.description):
                path = get_inventory_path(chosen.label, holding.statements)
                check_unique(draft.owners, chosen.label, chosen.description, path=path, besides={edit.entity})
        case Mentions():
            check_live(draft, edit.entity)


def check_live(draft: Draft, entity: EntityId) -> None:
    if entity not in draft.known:
        raise UnknownEntity(entity)
    if (target := draft.targets[entity]) != entity:
        raise Redirected(entity, target)


def check_claims(draft: Draft, claims: list[Claim]) -> None:
    for claim in claims:
        for entity in list_claim_entities(claim):
            if entity not in draft.known:
                raise UnknownEntity(entity)
        for reference in claim.references:
            if reference not in draft.references:
                raise UnknownReference(reference)


def ensure_entity(draft: Draft, edit: Edits) -> EntityId:
    match edit:
        case Create(prefix=prefix):
            entity = take_id(draft.counters, prefix)
            draft.created.append(entity)
            draft.known.add(entity)
            draft.targets[entity] = entity
            draft.holdings[entity] = build_empty_holding(entity)
            return entity
        case Update(entity=entity) | Terms(entity=entity) | Mentions(entity=entity):
            return entity


def save_draft(connection: Connection, draft: Draft, agent: Agent, now: datetime) -> None:
    add_entities(connection, draft.created)
    save_counters(connection, draft.counters)
    record_changes(connection, agent, now, draft.bodies)
