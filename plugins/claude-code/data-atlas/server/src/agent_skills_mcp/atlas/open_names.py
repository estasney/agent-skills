"""The names of the open forms that a store holds: where the known model has no type."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyStatement,
    Authority,
    CategoryDeclaration,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    DatasetDeclaration,
    DatasetIndex,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Formula,
    Gap,
    GlossaryDeclaration,
    KindOfSystem,
    Meaning,
    Name,
    NamespaceDeclaration,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PartDeclaration,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SameAs,
    SystemDeclaration,
    Usage,
)


class OpenForm(StrEnum):
    """The open form that holds a name."""

    element = "element kind"
    relation = "relation kind"
    field = "field"


@dataclass(frozen=True, order=True)
class OpenNameCount:
    """A name of an open form, with the count of its claims in force: a place where the known model has no type."""

    form: OpenForm
    name: str
    claims: int


def open_name_counts(statements: Iterable[AnyStatement]) -> list[OpenNameCount]:
    """
    Each kind name of an open element, each kind name of an open relation and each field name of an open field
    value, with the count of the statements that hold it.
    """
    counts: Counter[tuple[OpenForm, str]] = Counter()
    for statement in statements:
        match statement:
            case OpenDeclaration(ref=ref):
                counts[OpenForm.element, ref.element_kind] += 1
            case OpenRelation(relation=relation):
                counts[OpenForm.relation, relation] += 1
            case OpenFieldValue(field_name=field):
                counts[OpenForm.field, field] += 1
            case (
                SystemDeclaration()
                | CodebaseDeclaration()
                | NamespaceDeclaration()
                | DatasetDeclaration()
                | FieldDeclaration()
                | ProcessDeclaration()
                | ConceptDeclaration()
                | RuleDeclaration()
                | GlossaryDeclaration()
                | CategoryDeclaration()
                | ClassificationDeclaration()
                | PersonDeclaration()
                | PartDeclaration()
                | KindOfSystem()
                | Owner()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | ConceptCategory()
                | Abbreviation()
                | Usage()
                | Relationship()
                | RuleScope()
                | Formula()
                | Gap()
                | SameAs()
            ):
                pass
            case _:
                assert_never(statement)
    return [OpenNameCount(form, name, count) for (form, name), count in counts.items()]


def most_used_first(counts: Iterable[OpenNameCount]) -> list[OpenNameCount]:
    """The names with the most claims first, then by form and name."""
    return sorted(counts, key=lambda count: (-count.claims, count.form, count.name))
