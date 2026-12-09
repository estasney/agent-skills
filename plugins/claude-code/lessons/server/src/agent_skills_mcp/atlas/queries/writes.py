from datetime import UTC, datetime
from typing import assert_never

from sqlalchemy import Delete, Insert, delete, insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import OtherName
from agent_skills_mcp.atlas.claims import Claim, Inference, Passage, Report
from agent_skills_mcp.atlas.refs import Ref, SystemRef, container_of, key_of, name_of
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyDeclaration,
    Authority,
    CategoryDeclaration,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    DatasetIndex,
    Declaration,
    Derivation,
    Description,
    ForeignKey,
    Formula,
    Gap,
    GlossaryDeclaration,
    KindOfSystem,
    Meaning,
    Name,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SameAs,
    SystemDeclaration,
    Transformation,
    Usage,
    declaration_kind,
)
from agent_skills_mcp.atlas.units import DocumentText


def utc_text(moment: datetime) -> str:
    """Sortable UTC text."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def build_document_insert(source: DocumentText) -> Insert:
    """Known revision skipped."""
    return (
        sqlite_insert(orm.Document)
        .values(
            document=source.document,
            revision=source.revision,
            text=source.text,
            about=source.about,
            reader=source.reader,
            kind=source.kind,
        )
        .on_conflict_do_nothing()
    )


def build_claim_insert(project: str, claim: Claim) -> Insert:
    """Insert without a state. A stored id is skipped, with row count 0."""
    match claim.evidence:
        case Passage(document=document, revision=revision, first_line=first_line, last_line=last_line):
            pass
        case Report() | Inference():
            document, revision, first_line, last_line = None, None, None, None
        case _:
            assert_never(claim.evidence)
    return (
        sqlite_insert(orm.Claim)
        .values(
            id=claim.id,
            project=project,
            kind=claim.statement.kind,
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


def build_thing_insert(claim_id: str, statement: AnyDeclaration) -> Insert:
    """The row of the declared thing. An existing row is kept."""
    match statement:
        case SystemDeclaration(part_of=SystemRef() as part_of):
            container: Ref | None = part_of
        case OpenDeclaration(home=home):
            container = home
        case _:
            container = container_of(statement.ref)
    match statement:
        case (
            OpenDeclaration(name=written)
            | ConceptDeclaration(name=str() as written)
            | SystemDeclaration(name=str() as written)
            | CodebaseDeclaration(name=str() as written)
            | RuleDeclaration(name=str() as written)
        ):
            name = written
        case _:
            name = name_of(statement.ref)
    return (
        sqlite_insert(orm.Thing)
        .values(
            key=key_of(statement.ref),
            kind=declaration_kind(statement.ref),
            container=None if container is None else key_of(container),
            name=name,
            claim=claim_id,
        )
        .on_conflict_do_nothing()
    )


def statement_inserts(claim: Claim) -> list[Insert]:
    """Existing thing kept."""
    statement = claim.statement
    match statement:
        case GlossaryDeclaration():
            return [
                build_thing_insert(claim.id, statement),
                insert(orm.Glossary).values(claim=claim.id, glossary=key_of(statement.ref), name=statement.name),
            ]
        case CategoryDeclaration():
            return [
                build_thing_insert(claim.id, statement),
                insert(orm.Category).values(
                    claim=claim.id,
                    category=key_of(statement.ref),
                    glossary=key_of(statement.ref.container),
                    name=statement.name,
                    parent=None if statement.parent is None else key_of(statement.parent),
                ),
            ]
        case ClassificationDeclaration():
            return [
                build_thing_insert(claim.id, statement),
                insert(orm.Classification).values(
                    claim=claim.id,
                    classification=key_of(statement.ref),
                    name=statement.name,
                    description=statement.description,
                ),
            ]
        case PersonDeclaration():
            return [
                build_thing_insert(claim.id, statement),
                insert(orm.Person).values(claim=claim.id, person=key_of(statement.ref), name=statement.name),
            ]
        case Declaration():
            return [build_thing_insert(claim.id, statement)]
        case Name():
            return [insert(orm.Name).values(claim=claim.id, subject=key_of(statement.subject), name=statement.name)]
        case Description():
            return [
                insert(orm.Description).values(claim=claim.id, subject=key_of(statement.subject), text=statement.text)
            ]
        case Derivation():
            match statement.transformation:
                case Transformation() as known:
                    direct = known.is_direct
                case OtherName():
                    direct = False
                case _:
                    assert_never(statement.transformation)
            return [
                insert(orm.Derivation).values(
                    claim=claim.id,
                    target=key_of(statement.target),
                    source=key_of(statement.source),
                    transformation=statement.transformation.value,
                    direct=int(direct),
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
                    relation=statement.relation.value,
                    other=key_of(statement.other),
                )
            ]
        case ConceptGlossary():
            return [
                insert(orm.ConceptGlossary).values(
                    claim=claim.id, concept=key_of(statement.concept), glossary=key_of(statement.glossary)
                )
            ]
        case ConceptCategory():
            return [
                insert(orm.ConceptCategory).values(
                    claim=claim.id, concept=key_of(statement.concept), category=key_of(statement.category)
                )
            ]
        case Abbreviation():
            return [
                insert(orm.Abbreviation).values(claim=claim.id, concept=key_of(statement.concept), text=statement.text)
            ]
        case Usage():
            return [insert(orm.Usage).values(claim=claim.id, concept=key_of(statement.concept), text=statement.text)]
        case KindOfSystem():
            return [
                insert(orm.SystemKind).values(
                    claim=claim.id,
                    system=key_of(statement.subject),
                    system_kind=statement.system_kind.value,
                    product=statement.product,
                )
            ]
        case PersonRole():
            return [
                insert(orm.PersonRole).values(claim=claim.id, person=key_of(statement.subject), role=statement.role)
            ]
        case Authority():
            return [
                insert(orm.Authority).values(
                    claim=claim.id, person=key_of(statement.subject), authority=statement.authority
                )
            ]
        case Owner():
            return [insert(orm.Owner).values(claim=claim.id, subject=key_of(statement.subject), text=statement.text)]
        case PrimaryKey():
            return [
                insert(orm.PrimaryKey).values(
                    [
                        {
                            "claim": claim.id,
                            "dataset": key_of(field.container),
                            "position": position,
                            "field": key_of(field),
                        }
                        for position, field in enumerate(statement.fields, 1)
                    ]
                )
            ]
        case ForeignKey():
            return [
                insert(orm.ForeignKeyPair).values(
                    [
                        {
                            "claim": claim.id,
                            "dataset": key_of(field.container),
                            "referenced_dataset": key_of(referenced.container),
                            "name": statement.name,
                            "position": position,
                            "field": key_of(field),
                            "referenced_field": key_of(referenced),
                        }
                        for position, (field, referenced) in enumerate(
                            zip(statement.fields, statement.references, strict=True), 1
                        )
                    ]
                )
            ]
        case DatasetIndex():
            return [
                insert(orm.DatasetIndex).values(
                    [
                        {
                            "claim": claim.id,
                            "dataset": key_of(field.container),
                            "name": statement.name,
                            "is_unique": int(statement.unique),
                            "position": position,
                            "field": key_of(field),
                        }
                        for position, field in enumerate(statement.fields, 1)
                    ]
                )
            ]
        case ClassificationAssignment():
            return [
                insert(orm.ClassificationAssignment).values(
                    claim=claim.id,
                    classification=key_of(statement.classification),
                    target=key_of(statement.target),
                    propagate=int(statement.propagate),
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
                    [{"claim": claim.id, "field": key_of(ref)} for ref in statement.inputs]
                ),
            ]
        case Gap():
            return [
                insert(orm.Gap).values(
                    claim=claim.id,
                    subject=key_of(statement.subject),
                    missing=statement.missing,
                    cause=statement.cause.value,
                )
            ]
        case OpenFieldValue():
            return [
                insert(orm.OpenField).values(
                    claim=claim.id, element=key_of(statement.element), field=statement.field_name, value=statement.value
                )
            ]
        case OpenRelation():
            return [
                insert(orm.OpenRelation).values(
                    claim=claim.id,
                    subject=key_of(statement.subject),
                    relation=statement.relation,
                    other=key_of(statement.other),
                    description=statement.description,
                )
            ]
        case SameAs():
            return [
                insert(orm.SameAs).values(claim=claim.id, merged=key_of(statement.merged), kept=key_of(statement.kept))
            ]
        case _:
            assert_never(statement)


def statement_deletes(claim_id: str) -> list[Delete]:
    """Delete the claim's statement rows."""
    return [
        delete(orm.Thing).where(orm.Thing.claim == claim_id),
        delete(orm.Name).where(orm.Name.claim == claim_id),
        delete(orm.Description).where(orm.Description.claim == claim_id),
        delete(orm.Derivation).where(orm.Derivation.claim == claim_id),
        delete(orm.Access).where(orm.Access.claim == claim_id),
        delete(orm.Meaning).where(orm.Meaning.claim == claim_id),
        delete(orm.ConceptRelation).where(orm.ConceptRelation.claim == claim_id),
        delete(orm.Glossary).where(orm.Glossary.claim == claim_id),
        delete(orm.Category).where(orm.Category.claim == claim_id),
        delete(orm.ConceptGlossary).where(orm.ConceptGlossary.claim == claim_id),
        delete(orm.ConceptCategory).where(orm.ConceptCategory.claim == claim_id),
        delete(orm.Abbreviation).where(orm.Abbreviation.claim == claim_id),
        delete(orm.Usage).where(orm.Usage.claim == claim_id),
        delete(orm.SystemKind).where(orm.SystemKind.claim == claim_id),
        delete(orm.Owner).where(orm.Owner.claim == claim_id),
        delete(orm.PrimaryKey).where(orm.PrimaryKey.claim == claim_id),
        delete(orm.ForeignKeyPair).where(orm.ForeignKeyPair.claim == claim_id),
        delete(orm.DatasetIndex).where(orm.DatasetIndex.claim == claim_id),
        delete(orm.Classification).where(orm.Classification.claim == claim_id),
        delete(orm.ClassificationAssignment).where(orm.ClassificationAssignment.claim == claim_id),
        delete(orm.Relationship).where(orm.Relationship.claim == claim_id),
        delete(orm.RelationshipField).where(orm.RelationshipField.claim == claim_id),
        delete(orm.RuleScope).where(orm.RuleScope.claim == claim_id),
        delete(orm.Formula).where(orm.Formula.claim == claim_id),
        delete(orm.FormulaInput).where(orm.FormulaInput.claim == claim_id),
        delete(orm.Gap).where(orm.Gap.claim == claim_id),
        delete(orm.OpenField).where(orm.OpenField.claim == claim_id),
        delete(orm.OpenRelation).where(orm.OpenRelation.claim == claim_id),
        delete(orm.SameAs).where(orm.SameAs.claim == claim_id),
    ]
