"""
The boundary for statements that the orchestrating agent or a person submits directly.

Their evidence is a report, which a verifier cannot open again. So this boundary accepts only what a person
decides or names: things, names, descriptions, how concepts relate, and where rules apply. A statement about
how data flows, what data holds or how a concept is computed (a derivation, an access, a meaning, a formula)
needs a passage, and goes through an extraction, also when its source is a note or a glossary.
"""

from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Report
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
from agent_skills_mcp.atlas.submission import Accepted, Refused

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
    """
    `declared` holds the key of each declared thing that the statements mention. A statement may mention a
    thing that another statement of the same submission declares.
    """
    missing = undeclared(statements, declared)
    if missing:
        return Refused(tuple(f"{key} is not declared: add its declaration to the statements" for key in missing))
    return Accepted(tuple(Claim.record(statement, report, producer, recorded) for statement in statements))
