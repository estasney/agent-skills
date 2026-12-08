from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Report, Script, stated_by_a_person
from agent_skills_mcp.atlas.glossary import GlossaryGrounding, glossary_problems
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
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
    Description,
    FieldDeclaration,
    ForeignKey,
    GlossaryDeclaration,
    KindOfSystem,
    Name,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PersonDeclaration,
    PersonRole,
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
    | PersonDeclaration
    | Name
    | Description
    | ConceptRelation
    | ConceptGlossary
    | ConceptCategory
    | Abbreviation
    | Usage
    | KindOfSystem
    | Owner
    | PersonRole
    | Authority
    | PrimaryKey
    | ForeignKey
    | DatasetIndex
    | ClassificationAssignment
    | RuleScope
    | OpenDeclaration
    | OpenFieldValue
    | OpenRelation,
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
    """Accept or refuse direct statements. Only the user states an authority: an agent's own is refused."""
    missing = undeclared(statements, declared)
    misplaced = glossary_problems(dict(enumerate(statements)), glossaries)
    claims = tuple(Claim.record(statement, report, producer, recorded) for statement in statements)
    not_the_user = [
        position
        for position, claim in enumerate(claims)
        if isinstance(claim.statement, Authority) and not stated_by_a_person(claim)
    ]
    if missing or misplaced or not_the_user:
        return Refused(
            (
                *(f"{key} is not declared: add its declaration to the statements" for key in missing),
                *(f"statements.{problem.position}: {problem.text}" for problem in misplaced),
                *(
                    f"statements.{position}: only the user states an authority: record the user's words with the "
                    "origin user"
                    for position in not_the_user
                ),
            )
        )
    return Accepted(claims)


def declared_codebases(statements: Sequence[ControlledStatement]) -> list[str]:
    return [key_of(statement.ref) for statement in statements if isinstance(statement, CodebaseDeclaration)]
