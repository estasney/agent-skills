"""
The single-value choice: the rule of precedence that selects one value for a single-valued field among the claims
in force. It orders claims by stated steps. It is not a score and states no level.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Self, assert_never

from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Person, State, Upheld, stated_by_a_person
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.sources import SourceOrder, SourcePlace
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyStatement,
    Authority,
    AuthorityLevel,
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
    Owner,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
    Usage,
)
from agent_skills_mcp.atlas.support import CitedPassage, CitedReport, Support


class Step(StrEnum):
    """The steps of the single-value choice, in the order the rule applies them."""

    person = "person"
    """A claim that a person stated or upheld comes first."""
    state = "state"
    """The state, in the order upheld, unverified, contested, stale."""
    source = "source"
    """The source order of the field: a report first, then the kinds of the order, then every other kind."""
    authority = "authority"
    """The authority of the speaker: authoritative, informed, unknown."""
    time = "time"
    """The earliest recorded time."""
    claim_id = "claim id"
    """The smallest claim id."""


@dataclass(frozen=True)
class Precedence:
    """What the single-value choice reads of one claim that is not rejected, for one source order."""

    by_person: bool
    state: State
    source: SourcePlace
    authority: AuthorityLevel
    recorded: datetime
    claim: ClaimId

    @classmethod
    def of(cls, support: Support, order: SourceOrder) -> Self:
        """
        A person upholds a claim when the latest verdict of a person upholds it. Evidence that is not a transcript
        passage, and a passage without a speaker, count as authority unknown. A passage with several speakers
        takes the lowest authority among them.
        """
        if support.state is State.rejected:
            raise ValueError(f"the rejected claim {support.claim.id} does not compete for a value")
        by_persons = [verdict for verdict in support.verdicts if isinstance(verdict.producer, Person)]
        match support.evidence:
            case CitedPassage(kind=kind, speakers=speakers):
                place = SourcePlace.of(kind, order)
                levels = [speaker.authority for speaker in speakers] or [AuthorityLevel.unknown]
            case CitedReport():
                place = SourcePlace.of(None, order)
                levels = [AuthorityLevel.unknown]
            case _:
                assert_never(support.evidence)
        return cls(
            by_person=stated_by_a_person(support.claim) or bool(by_persons and isinstance(by_persons[-1], Upheld)),
            state=support.state,
            source=place,
            authority=max(levels, key=AuthorityLevel.precedence.index),
            recorded=support.claim.recorded,
            claim=support.claim.id,
        )

    @property
    def steps(self) -> tuple[bool, int, SourcePlace, int, datetime, str]:
        """One value for each step, in the order of `Step`. The claim with the smaller values comes first."""
        return (
            not self.by_person,
            State.precedence.index(self.state),
            self.source,
            AuthorityLevel.precedence.index(self.authority),
            self.recorded,
            self.claim,
        )

    def deciding_step(self, other: Self) -> Step:
        """The first step at which this claim and the other differ."""
        for step, mine, theirs in zip(Step, self.steps, other.steps, strict=True):
            if mine != theirs:
                return step
        raise ValueError(f"the claim {self.claim} does not compete with itself")


class FieldChoice(StrEnum):
    """How one value of a single-valued field is selected."""

    precedence = "precedence"
    """The single-value choice."""
    latest = "latest"
    """The latest claim in force, as for the standing of a person."""


@dataclass(frozen=True)
class SingleValuedField:
    """A single-valued field of one thing. The claims whose statements give it a value compete for it."""

    identity: tuple[str, ...]
    order: SourceOrder
    choice: FieldChoice = FieldChoice.precedence


def single_valued_field(statement: AnyStatement) -> SingleValuedField | None:
    """The single-valued field that a statement gives a value, or None when the statement adds to the others."""
    structure, meaning = SourceOrder.structure, SourceOrder.meaning
    match statement:
        case SystemDeclaration(ref=ref) | NamespaceDeclaration(ref=ref) | FieldDeclaration(ref=ref):
            return SingleValuedField((statement.kind, key_of(ref)), structure)
        case (
            ConceptDeclaration(ref=ref)
            | RuleDeclaration(ref=ref)
            | GlossaryDeclaration(ref=ref)
            | CategoryDeclaration(ref=ref)
            | PersonDeclaration(ref=ref)
            | ClassificationDeclaration(ref=ref)
        ):
            return SingleValuedField((statement.kind, key_of(ref)), meaning)
        case CodebaseDeclaration() | DatasetDeclaration() | ProcessDeclaration():
            return None
        case Description(subject=subject):
            return SingleValuedField((statement.kind, key_of(subject)), meaning)
        case Derivation(target=target, source=source, process=process):
            done_by = "" if process is None else key_of(process)
            return SingleValuedField((statement.kind, key_of(target), key_of(source), done_by), structure)
        case Meaning(concept=concept, asset=asset):
            return SingleValuedField((statement.kind, key_of(concept), key_of(asset)), meaning)
        case ConceptGlossary(concept=concept) | Abbreviation(concept=concept) | Usage(concept=concept):
            return SingleValuedField((statement.kind, key_of(concept)), meaning)
        case KindOfSystem(subject=subject):
            return SingleValuedField((statement.kind, key_of(subject)), structure)
        case Owner(subject=subject):
            return SingleValuedField((statement.kind, key_of(subject)), structure)
        case PersonRole(subject=subject) | Authority(subject=subject):
            return SingleValuedField((statement.kind, key_of(subject)), meaning, FieldChoice.latest)
        case PrimaryKey(fields=fields):
            return SingleValuedField((statement.kind, key_of(fields[0].container)), structure)
        case ForeignKey(fields=fields, references=references):
            keys = (*(key_of(ref) for ref in fields), "->", *(key_of(ref) for ref in references))
            return SingleValuedField((statement.kind, *keys), structure)
        case DatasetIndex(fields=fields, name=name):
            return SingleValuedField((statement.kind, key_of(fields[0].container), name), structure)
        case ClassificationAssignment(classification=classification, target=target):
            return SingleValuedField((statement.kind, key_of(classification), key_of(target)), meaning)
        case Relationship(left=left, right=right):
            keys = (*(key_of(ref) for ref in left), "=", *(key_of(ref) for ref in right))
            return SingleValuedField((statement.kind, *keys), structure)
        case RuleScope(rule=rule, scope=scope, having_field=having_field):
            having = "" if having_field is None else having_field
            return SingleValuedField((statement.kind, key_of(rule), key_of(scope), having), meaning)
        case Name() | Access() | ConceptRelation() | ConceptCategory() | Formula() | Gap():
            return None
        case _:
            assert_never(statement)
