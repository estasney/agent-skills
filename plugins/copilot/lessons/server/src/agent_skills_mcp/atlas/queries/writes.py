"""Statements that write the rows of one claim, and the text form of a time that the index stores and sorts."""

from datetime import UTC, datetime
from typing import assert_never

from sqlalchemy import Delete, Insert, delete, insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Passage, Report
from agent_skills_mcp.atlas.refs import container_of, key_of, name_of
from agent_skills_mcp.atlas.statements import (
    Access,
    CodebaseDeclaration,
    ConceptDeclaration,
    ConceptRelation,
    DatasetDeclaration,
    Derivation,
    Description,
    FieldDeclaration,
    Formula,
    Gap,
    Meaning,
    Name,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
)


def utc_text(moment: datetime) -> str:
    """Times in one zone and with every digit compare as text in the order of time, so the index sorts them."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def claim_insert(claim: Claim) -> Insert:
    """
    Adds the claim without a state, so that the caller works the state out. A claim whose id is stored is the same
    statement on the same evidence, and the insert skips it: its row count is then 0.
    """
    match claim.evidence:
        case Passage(document=document, revision=revision, first_line=first_line, last_line=last_line):
            pass
        case Report():
            document, revision, first_line, last_line = None, None, None, None
        case _:
            assert_never(claim.evidence)
    return (
        sqlite_insert(orm.Claim)
        .values(
            id=claim.id,
            kind=claim.statement.kind,
            state="",
            producer_kind=claim.producer.kind,
            producer_name=claim.producer.name,
            evidence_kind=claim.evidence.kind,
            document=document,
            revision=revision,
            first_line=first_line,
            last_line=last_line,
            recorded=utc_text(claim.recorded),
            record=claim.model_dump_json(),
        )
        .on_conflict_do_nothing()
    )


def statement_inserts(claim: Claim) -> list[Insert]:
    """The rows of the claim's statement in the statement tables. A thing that is declared already keeps its row."""
    statement = claim.statement
    match statement:
        case (
            SystemDeclaration()
            | CodebaseDeclaration()
            | DatasetDeclaration()
            | FieldDeclaration()
            | ProcessDeclaration()
            | ConceptDeclaration()
            | RuleDeclaration()
        ):
            container = container_of(statement.ref)
            return [
                sqlite_insert(orm.Thing)
                .values(
                    key=key_of(statement.ref),
                    kind=statement.ref.kind,
                    container=None if container is None else key_of(container),
                    name=name_of(statement.ref),
                    claim=claim.id,
                )
                .on_conflict_do_nothing()
            ]
        case Name():
            return [insert(orm.Name).values(claim=claim.id, subject=key_of(statement.subject), name=statement.name)]
        case Description():
            return [
                insert(orm.Description).values(claim=claim.id, subject=key_of(statement.subject), text=statement.text)
            ]
        case Derivation():
            return [
                insert(orm.Derivation).values(
                    claim=claim.id,
                    target=key_of(statement.target),
                    source=key_of(statement.source),
                    transformation=statement.transformation.value,
                    direct=int(statement.transformation.is_direct),
                    process=None if statement.process is None else key_of(statement.process),
                    expression=statement.expression,
                )
            ]
        case Access():
            return [
                insert(orm.Access).values(
                    claim=claim.id,
                    process=key_of(statement.process),
                    asset=key_of(statement.asset),
                    mode=statement.mode,
                )
            ]
        case Meaning():
            return [
                insert(orm.Meaning).values(
                    claim=claim.id,
                    asset=key_of(statement.asset),
                    concept=key_of(statement.concept),
                    match=statement.match,
                    restriction=statement.restriction,
                )
            ]
        case ConceptRelation():
            return [
                insert(orm.ConceptRelation).values(
                    claim=claim.id,
                    subject=key_of(statement.subject),
                    relation=statement.relation,
                    other=key_of(statement.other),
                )
            ]
        case Relationship():
            return [
                insert(orm.Relationship).values(
                    claim=claim.id,
                    left_dataset=key_of(statement.left[0].container),
                    right_dataset=key_of(statement.right[0].container),
                    cardinality=statement.cardinality,
                ),
                insert(orm.RelationshipField).values(
                    [
                        {
                            "claim": claim.id,
                            "position": position,
                            "left_field": key_of(left),
                            "right_field": key_of(right),
                        }
                        for position, (left, right) in enumerate(zip(statement.left, statement.right, strict=True))
                    ]
                ),
            ]
        case RuleScope():
            return [
                insert(orm.RuleScope).values(
                    claim=claim.id,
                    rule=key_of(statement.rule),
                    scope=key_of(statement.scope),
                    status=statement.status,
                    having_field=statement.having_field,
                )
            ]
        case Formula():
            return [
                insert(orm.Formula).values(
                    claim=claim.id, concept=key_of(statement.concept), expression=statement.expression
                ),
                insert(orm.FormulaInput).values(
                    [{"claim": claim.id, "field": key_of(field)} for field in statement.inputs]
                ),
            ]
        case Gap():
            return [
                insert(orm.Gap).values(
                    claim=claim.id,
                    subject=key_of(statement.subject),
                    missing=statement.missing,
                    cause=statement.cause,
                )
            ]
        case _:
            assert_never(statement)


def statement_deletes(claim_id: str) -> list[Delete]:
    """Removes the rows of the claim's statement from every statement table."""
    return [
        delete(orm.Thing).where(orm.Thing.claim == claim_id),
        delete(orm.Name).where(orm.Name.claim == claim_id),
        delete(orm.Description).where(orm.Description.claim == claim_id),
        delete(orm.Derivation).where(orm.Derivation.claim == claim_id),
        delete(orm.Access).where(orm.Access.claim == claim_id),
        delete(orm.Meaning).where(orm.Meaning.claim == claim_id),
        delete(orm.ConceptRelation).where(orm.ConceptRelation.claim == claim_id),
        delete(orm.Relationship).where(orm.Relationship.claim == claim_id),
        delete(orm.RelationshipField).where(orm.RelationshipField.claim == claim_id),
        delete(orm.RuleScope).where(orm.RuleScope.claim == claim_id),
        delete(orm.Formula).where(orm.Formula.claim == claim_id),
        delete(orm.FormulaInput).where(orm.FormulaInput.claim == claim_id),
        delete(orm.Gap).where(orm.Gap.claim == claim_id),
    ]
