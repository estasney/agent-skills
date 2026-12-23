from collections.abc import Sequence
from typing import Literal

from pydantic import Field

from agent_skills_mcp.atlas.holding import Holding
from agent_skills_mcp.atlas.ids import take_id
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.records import Body, Claim, Closed, EntityId, Statement
from agent_skills_mcp.atlas.statements import encode_value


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


def list_edited(edits: Sequence[Edits]) -> set[EntityId]:
    edited: set[EntityId] = set()
    for edit in edits:
        match edit:
            case Update(entity=entity) | Terms(entity=entity) | Mentions(entity=entity):
                edited.add(entity)
            case Create():
                pass
    return edited


def list_edit_claims(edit: Edits) -> list[Claim]:
    match edit:
        case Create(claims=claims) | Update(add=claims):
            return claims
        case Terms() | Mentions():
            return []


def choose_edit_claims(edit: Edits, holding: Holding) -> ClaimChange:
    match edit:
        case Update(add=add, remove=remove):
            return choose_claims(add, remove, holding.statements)
        case Create() | Terms() | Mentions():
            return choose_claims(list_edit_claims(edit), [], [])


def build_statements(counters: dict[str, int], entity: EntityId, claims: list[Claim]) -> list[Statement]:
    return [
        Statement(
            id=take_id(counters, "S"),
            subject=entity,
            property=claim.property,
            value=claim.value,
            references=claim.references,
        )
        for claim in claims
    ]


def choose_terms(edit: Terms, holding: Holding) -> ChosenTerms:
    return ChosenTerms(
        label=holding.label if edit.label is None else edit.label,
        description=holding.description if edit.description is None else edit.description,
    )


def build_body(edit: Edits, holding: Holding, statements: list[Statement], removed: list[str]) -> Body:
    match edit:
        case Create():
            return build_new_body(edit, statements)
        case Update():
            return Body(added=statements, removed=removed)
        case Terms():
            return build_term_body(edit, holding)
        case Mentions():
            return build_mention_body(edit, holding)


def build_mention_body(edit: Mentions, holding: Holding) -> Body:
    held = set(holding.mentions)
    names = holding.list_names()
    return Body(
        aliases_added=sorted({each for each in edit.add_aliases if each not in names}),
        mentions_added=sorted(set(edit.add) - held),
        mentions_removed=sorted(set(edit.remove) & held),
    )


def build_term_body(edit: Terms, holding: Holding) -> Body:
    chosen = choose_terms(edit, holding)
    return Body(
        label=chosen.label,
        set_label=chosen.label != holding.label,
        description=chosen.description,
        set_description=chosen.description != holding.description,
        aliases_added=sorted(
            {each for each in edit.add_aliases if each not in holding.aliases and each != chosen.label}
        ),
    )
