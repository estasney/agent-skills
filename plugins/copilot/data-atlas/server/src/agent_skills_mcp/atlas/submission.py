"""
The boundary between an extracting agent and the atlas.

The agent's return is text. It becomes claims only if every part of it parses, cites lines of the unit that
the agent was given, mentions only declared things, and says how each rule required on a source reaches what is
derived from it. One problem refuses the whole return, and every problem of the return is listed at once.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Annotated, Self, assert_never

from pydantic import AwareDatetime, Field, PositiveInt, ValidationError, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, Text
from agent_skills_mcp.atlas.claims import Agent, Claim, Passage
from agent_skills_mcp.atlas.refs import DatasetRef, FieldRef, key_of
from agent_skills_mcp.atlas.statements import (
    Access,
    AnyStatement,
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
    declared_by,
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
    """What one unit of source shows."""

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
class RequiredRule:
    rule: str
    """The key of the rule."""
    expression: str | None


@dataclass(frozen=True)
class DatasetFlow:
    """Data of the target dataset comes from the source dataset. A field stands for its dataset."""

    source: DatasetRef
    target: DatasetRef


@dataclass(frozen=True)
class Grounding:
    """What the atlas holds that an extraction must agree with."""

    declared: AbstractSet[str]
    """The key of each declared thing."""
    required_rules: Mapping[str, Sequence[RequiredRule]]
    """The rules required on each source of `dataset_flows`, by the key of the source."""
    held_scopes: Sequence[RuleScope]
    """The rule scopes that the atlas holds on the targets of `dataset_flows`."""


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


def undeclared_problems(findings: Sequence[Finding], declared: AbstractSet[str]) -> list[str]:
    """
    A thing that one finding declares counts as declared for every finding. For a thing that is not declared,
    the line suggests a few declared things of the same kind with the same last name.
    """
    known = declared | {key_of(ref) for finding in findings if (ref := declared_by(finding.statement)) is not None}
    mentioned_in: defaultdict[str, list[int]] = defaultdict(list)
    for position, finding in enumerate(findings):
        for key in undeclared([finding.statement], known):
            mentioned_in[key].append(position)

    def suggestion(key: str) -> str:
        kind = key.split(":", 1)[0]
        last_name = key.rsplit("/", 1)[-1]
        similar = sorted(
            other for other in declared if other.split(":", 1)[0] == kind and other.rsplit("/", 1)[-1] == last_name
        )
        return f"; declared with that name: {', '.join(similar[:3])}" if similar else ""

    return [
        f"{', '.join(f'findings.{position}' for position in found)}: {key} is not declared{suggestion(key)}"
        for key, found in mentioned_in.items()
    ]


def dataset_of(ref: DatasetRef | FieldRef) -> DatasetRef:
    match ref:
        case DatasetRef():
            return ref
        case FieldRef():
            return ref.container
        case _:
            assert_never(ref)


def dataset_flows(statements: Iterable[AnyStatement]) -> tuple[DatasetFlow, ...]:
    """The datasets that the derivations among the statements connect, each pair once, in order."""
    flows = (
        DatasetFlow(source=dataset_of(statement.source), target=dataset_of(statement.target))
        for statement in statements
        if isinstance(statement, Derivation)
    )
    return tuple(dict.fromkeys(flow for flow in flows if flow.source != flow.target))


def rule_problems(findings: Sequence[Finding], grounding: Grounding) -> list[str]:
    """
    A rule required on a source must have a scope on each dataset derived from it, so a reader of the target
    learns whether the process applied the rule. A scope of any status, in the atlas or in the findings, answers.
    """
    statements = [finding.statement for finding in findings]
    scoped = {
        (key_of(scope.rule), key_of(scope.scope))
        for scope in (
            *grounding.held_scopes,
            *(statement for statement in statements if isinstance(statement, RuleScope)),
        )
    }
    first_positions: dict[DatasetFlow, int] = {}
    for position, statement in enumerate(statements):
        for flow in dataset_flows([statement]):
            first_positions.setdefault(flow, position)
    problems: list[str] = []
    for flow, position in first_positions.items():
        source, target = key_of(flow.source), key_of(flow.target)
        for required in grounding.required_rules.get(source, ()):
            if (required.rule, target) in scoped:
                continue
            expression = "" if required.expression is None else f" [{required.expression}]"
            problems.append(
                f"findings.{position}: {required.rule}{expression} is required on {source}, and {target} derives "
                f"from it: add a rule_scope of this rule on {target}, with status holds if the process applies "
                "the rule and required if it does not"
            )
    return problems


def accept_extraction(
    extraction: Extraction, unit: SourceUnit, grounding: Grounding, producer: Agent, recorded: AwareDatetime
) -> Accepted | Refused:
    findings = extraction.findings
    problems = [
        *(
            f"findings.{position}: {problem}"
            for position, finding in enumerate(findings)
            if (problem := citation_problem(finding, unit)) is not None
        ),
        *undeclared_problems(findings, grounding.declared),
        *rule_problems(findings, grounding),
    ]
    if problems:
        return Refused(tuple(problems))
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
    returned: str, unit: SourceUnit, grounding: Grounding, producer: Agent, recorded: AwareDatetime
) -> Accepted | Refused:
    """For a return that arrives as text."""
    try:
        extraction = Extraction.model_validate_json(returned)
    except ValidationError as error:
        return Refused(validation_problems(error))
    return accept_extraction(extraction, unit, grounding, producer, recorded)
