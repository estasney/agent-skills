"""
The boundary between an extracting agent and the atlas.

The agent's return is text. It becomes claims only if every part of it parses, cites lines of the unit that
the agent was given, and mentions only declared things. One problem refuses the whole return.
"""

from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, PositiveInt, ValidationError, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, Text
from agent_skills_mcp.atlas.claims import Agent, Claim, Passage
from agent_skills_mcp.atlas.statements import (
    Access,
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
    undeclared,
)

# An extracting agent cannot declare a system, a codebase or a concept. The user names the systems and
# codebases, and a controlled step declares concepts, so that one idea does not get several keys.
type ExtractedStatement = Annotated[
    DatasetDeclaration
    | FieldDeclaration
    | ProcessDeclaration
    | RuleDeclaration
    | Name
    | Description
    | Derivation
    | Access
    | Meaning
    | ConceptRelation
    | Relationship
    | RuleScope
    | Formula
    | Gap,
    Field(discriminator="kind"),
]


class Finding(AtlasRecord):
    """One statement with the lines of the unit that show it."""

    statement: ExtractedStatement
    first_line: PositiveInt
    last_line: PositiveInt
    quote: Text = Field(description="Text copied from the cited lines that shows the statement.")

    @model_validator(mode="after")
    def check_line_order(self) -> Self:
        if self.last_line < self.first_line:
            raise ValueError("last_line must not be before first_line")
        return self


class Extraction(AtlasRecord):
    """What an extracting agent returns for one unit of source. Its JSON schema is the required form of the return."""

    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class SourceUnit:
    """The lines that one agent was given. The ledger supplies them, so an agent cannot cite another document."""

    document: str
    revision: str
    first_line: int
    lines: tuple[str, ...]

    @property
    def last_line(self) -> int:
        return self.first_line + len(self.lines) - 1


@dataclass(frozen=True)
class Accepted:
    claims: tuple[Claim, ...]


@dataclass(frozen=True)
class Refused:
    """Nothing from the return entered the atlas. The agent corrects each problem and returns again."""

    problems: tuple[str, ...]


def citation_problem(finding: Finding, unit: SourceUnit) -> str | None:
    if finding.first_line < unit.first_line or finding.last_line > unit.last_line:
        return (
            f"lines {finding.first_line}-{finding.last_line} are outside the unit, "
            f"which holds lines {unit.first_line}-{unit.last_line}"
        )
    cited = unit.lines[finding.first_line - unit.first_line : finding.last_line - unit.first_line + 1]
    if " ".join(finding.quote.split()) not in " ".join(" ".join(cited).split()):
        return f"the quote is not in lines {finding.first_line}-{finding.last_line}: {finding.quote!r}"
    return None


def validation_problems(error: ValidationError) -> tuple[str, ...]:
    """One line per error: where it is, then what is wrong. An error of the whole input has no location."""
    return tuple(
        f"{location}: {problem['msg']}"
        if (location := ".".join(str(part) for part in problem["loc"]))
        else problem["msg"]
        for problem in error.errors()
    )


def accept_extraction(
    extraction: Extraction, unit: SourceUnit, declared: AbstractSet[str], producer: Agent, recorded: AwareDatetime
) -> Accepted | Refused:
    """`declared` holds the key of each declared thing that the extraction mentions."""
    citation_problems = [
        f"findings.{position}: {problem}"
        for position, finding in enumerate(extraction.findings)
        if (problem := citation_problem(finding, unit)) is not None
    ]
    undeclared_things = [
        f"{key} is not declared" for key in undeclared((finding.statement for finding in extraction.findings), declared)
    ]
    if citation_problems or undeclared_things:
        return Refused((*citation_problems, *undeclared_things))
    return Accepted(
        tuple(
            Claim.record(
                finding.statement,
                Passage(
                    kind="passage",
                    document=unit.document,
                    revision=unit.revision,
                    first_line=finding.first_line,
                    last_line=finding.last_line,
                    quote=finding.quote,
                ),
                producer,
                recorded,
            )
            for finding in extraction.findings
        )
    )


def parse_extraction(
    returned: str, unit: SourceUnit, declared: AbstractSet[str], producer: Agent, recorded: AwareDatetime
) -> Accepted | Refused:
    """For a return that arrives as text."""
    try:
        extraction = Extraction.model_validate_json(returned)
    except ValidationError as error:
        return Refused(validation_problems(error))
    return accept_extraction(extraction, unit, declared, producer, recorded)
