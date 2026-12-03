"""Direct submissions. Report evidence only."""

from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Report
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    CodebaseDeclaration,
    ConceptDeclaration,
    ConceptRelation,
    DatasetDeclaration,
    Description,
    FieldDeclaration,
    Name,
    ProcessDeclaration,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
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
    | Name
    | Description
    | ConceptRelation
    | RuleScope,
    Field(discriminator="kind"),
]


def accept_declarations(
    statements: Sequence[ControlledStatement],
    report: Report,
    declared: AbstractSet[str],
    producer: Agent | Person,
    recorded: AwareDatetime,
) -> Accepted | Refused:
    """Accept or refuse direct statements."""
    missing = undeclared(statements, declared)
    if missing:
        return Refused(tuple(f"{key} is not declared: add its declaration to the statements" for key in missing))
    return Accepted(tuple(Claim.record(statement, report, producer, recorded) for statement in statements))


def declared_codebases(statements: Sequence[ControlledStatement]) -> list[str]:
    return [key_of(statement.ref) for statement in statements if isinstance(statement, CodebaseDeclaration)]
