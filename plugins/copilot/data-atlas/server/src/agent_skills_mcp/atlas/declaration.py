from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Report, Script
from agent_skills_mcp.atlas.glossary import GlossaryGrounding, glossary_problems
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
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
    Description,
    FieldDeclaration,
    ForeignKey,
    GlossaryDeclaration,
    KindOfSystem,
    Name,
    Owner,
    PrimaryKey,
    ProcessDeclaration,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
    Usage,
    undeclared,
)

type ControlledStatement = Annotated[
    SystemDeclaration
    | CodebaseDeclaration
    | DatasetDeclaration
    | FieldDeclaration
    | ProcessDeclaration
    | ConceptDeclaration
    | RuleDeclaration
    | GlossaryDeclaration
    | CategoryDeclaration
    | ClassificationDeclaration
    | Name
    | Description
    | ConceptRelation
    | ConceptGlossary
    | ConceptCategory
    | Abbreviation
    | Usage
    | KindOfSystem
    | Owner
    | PrimaryKey
    | ForeignKey
    | DatasetIndex
    | ClassificationAssignment
    | RuleScope,
    Field(discriminator="kind"),
]


def accept_declarations(
    statements: Sequence[ControlledStatement],
    report: Report,
    declared: AbstractSet[str],
    glossaries: GlossaryGrounding,
    producer: Script | Agent | Person,
    recorded: AwareDatetime,
) -> Accepted | Refused:
    """Accept or refuse direct statements."""
    missing = undeclared(statements, declared)
    misplaced = glossary_problems(dict(enumerate(statements)), glossaries)
    if missing or misplaced:
        return Refused(
            (
                *(f"{key} is not declared: add its declaration to the statements" for key in missing),
                *(f"statements.{problem.position}: {problem.text}" for problem in misplaced),
            )
        )
    return Accepted(tuple(Claim.record(statement, report, producer, recorded) for statement in statements))


def declared_codebases(statements: Sequence[ControlledStatement]) -> list[str]:
    return [key_of(statement.ref) for statement in statements if isinstance(statement, CodebaseDeclaration)]
