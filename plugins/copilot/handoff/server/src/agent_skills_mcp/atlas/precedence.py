"""
The single-value choice: the rule of precedence that selects one value for a single-valued field among the claims
in force. It orders claims by stated steps. It is not a score and states no level.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Self, assert_never

from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Agent, Person, Rejected, Script, State, Upheld, stated_by_a_person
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
from agent_skills_mcp.atlas.support import CitedInference, CitedPassage, CitedReport, Support


class Step(StrEnum):
    """The steps of the single-value choice, in the order the rule applies them."""

    person = "person"
    """A claim that a person stated or upheld comes first."""
    decision = "decision"
    """Of two claims that a person stated or upheld, the later decision comes first."""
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
    decided: datetime | None
    state: State
    source: SourcePlace
    authority: AuthorityLevel
    recorded: datetime
    claim: ClaimId

    @classmethod
    def of(cls, support: Support, order: SourceOrder) -> Self:
        """
        A person upholds a claim when the latest verdict of a person upholds it. A stale claim does not pass the
        person step: a verdict on a text that has changed no longer holds. The decision of a claim that passes the
        person step is the later of the time of the claim, when a person stated it, and the time of the latest
        verdict of a person that upholds it. A claim that does not pass the person step has no decision. A passage
        with a speaker has the authority of its speaker. Any other evidence, a transcript passage without a speaker
        included, counts as authority unknown. An inference comes after every source kind of the order.
        """
        if support.state is State.rejected:
            raise ValueError(f"the rejected claim {support.claim.id} does not compete for a value")
        upheld_at: datetime | None = None
        for verdict in support.verdicts:
            match verdict.producer:
                case Person():
                    match verdict:
                        case Upheld(recorded=recorded):
                            upheld_at = recorded
                        case Rejected():
                            upheld_at = None
                        case _:
                            assert_never(verdict)
                case Script() | Agent():
                    pass
                case _:
                    assert_never(verdict.producer)
        match support.evidence:
            case CitedPassage(kind=kind, speaker=speaker):
                place = SourcePlace.of(kind, order)
                authority = AuthorityLevel.unknown if speaker is None else speaker.authority
            case CitedReport():
                place = SourcePlace.of(None, order)
                authority = AuthorityLevel.unknown
            case CitedInference():
                place = SourcePlace(after_report=True, inferred=True, unnamed=True, position=None)
                authority = AuthorityLevel.unknown
            case _:
                assert_never(support.evidence)
        stated_at = support.claim.recorded if stated_by_a_person(support.claim) else None
        decisions = [moment for moment in (stated_at, upheld_at) if moment is not None]
        by_person = support.state is not State.stale and bool(decisions)
        return cls(
            by_person=by_person,
            decided=max(decisions) if by_person else None,
            state=support.state,
            source=place,
            authority=authority,
            recorded=support.claim.recorded,
            claim=support.claim.id,
        )

    @property
    def steps(self) -> tuple[bool, float, int, SourcePlace, int, datetime, str]:
        """
        One value for each step, in the order of `Step`. The claim with the smaller values comes first. A later
        decision gives a smaller value; every claim without a decision gives the same value.
        """
        return (
            not self.by_person,
            0.0 if self.decided is None else -self.decided.timestamp(),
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


class FieldContent(StrEnum):
    """What the value of a single-valued field holds. Two values of a wording field are no question for the user."""

    fact = "fact"
    """A fact on which two sources can disagree, such as a data type."""
    wording = "wording"
    """Text that describes an element in the words of a source, such as a description."""


@dataclass(frozen=True)
class SingleValuedField:
    """A single-valued field of one thing. The claims whose statements give it a value compete for it."""

    identity: tuple[str, ...]
    order: SourceOrder
    choice: FieldChoice = FieldChoice.precedence
    content: FieldContent = FieldContent.fact


def single_valued_fields(statement: AnyStatement) -> tuple[SingleValuedField, ...]:
    """
    The single-valued fields that a statement gives a value, none when the statement adds to the others. A
    declaration competes only for the fields that it gives a value: the name and the definition of a concept are
    two fields. The description of a thing, the definition of a concept, the usage of a concept and the description
    of an open relation are wording fields; each other field is a fact field.
    """
    structure, meaning = SourceOrder.structure, SourceOrder.meaning
    fact, wording = FieldContent.fact, FieldContent.wording
    match statement:
        case SystemDeclaration(ref=ref, part_of=part_of, name=name):
            given = ((), part_of), (("name",), name)
            return tuple(
                SingleValuedField((statement.kind, key_of(ref), *facet), structure)
                for facet, value in given
                if value is not None
            )
        case CodebaseDeclaration(ref=ref, name=str()):
            return (SingleValuedField((statement.kind, key_of(ref), "name"), structure),)
        case PartDeclaration(ref=ref):
            return (SingleValuedField((statement.kind, key_of(ref)), structure),)
        case RuleDeclaration(ref=ref, name=name):
            written = () if name is None else (SingleValuedField((statement.kind, key_of(ref), "name"), meaning),)
            return (SingleValuedField((statement.kind, key_of(ref)), meaning), *written)
        case (
            NamespaceDeclaration(ref=ref, level=str())
            | FieldDeclaration(ref=ref, data_type=str())
            | FieldDeclaration(ref=ref, nullable=bool())
            | FieldDeclaration(ref=ref, default_value=str())
        ):
            return (SingleValuedField((statement.kind, key_of(ref)), structure),)
        case NamespaceDeclaration() | FieldDeclaration():
            return ()
        case ConceptDeclaration(ref=ref, name=name, definition=definition):
            given = (("name", name, fact), ("definition", definition, wording))
            return tuple(
                SingleValuedField((statement.kind, key_of(ref), facet), meaning, content=content)
                for facet, value, content in given
                if value is not None
            )
        case OpenDeclaration(ref=ref, home=home):
            placed = () if home is None else (SingleValuedField((statement.kind, key_of(ref), "home"), meaning),)
            return (SingleValuedField((statement.kind, key_of(ref)), meaning), *placed)
        case (
            GlossaryDeclaration(ref=ref)
            | CategoryDeclaration(ref=ref)
            | PersonDeclaration(ref=ref)
            | ClassificationDeclaration(ref=ref)
        ):
            return (SingleValuedField((statement.kind, key_of(ref)), meaning),)
        case CodebaseDeclaration() | DatasetDeclaration() | ProcessDeclaration():
            return ()
        case Description(subject=subject):
            return (SingleValuedField((statement.kind, key_of(subject)), meaning, content=wording),)
        case Derivation(target=target, source=source, process=process):
            done_by = "" if process is None else key_of(process)
            return (SingleValuedField((statement.kind, key_of(target), key_of(source), done_by), structure),)
        case Meaning(concept=concept, asset=asset):
            return (SingleValuedField((statement.kind, key_of(concept), key_of(asset)), meaning),)
        case ConceptGlossary(concept=concept) | Abbreviation(concept=concept):
            return (SingleValuedField((statement.kind, key_of(concept)), meaning),)
        case Usage(concept=concept):
            return (SingleValuedField((statement.kind, key_of(concept)), meaning, content=wording),)
        case KindOfSystem(subject=subject):
            return (SingleValuedField((statement.kind, key_of(subject)), structure),)
        case Owner(subject=subject):
            return (SingleValuedField((statement.kind, key_of(subject)), structure),)
        case PersonRole(subject=subject) | Authority(subject=subject):
            return (SingleValuedField((statement.kind, key_of(subject)), meaning, FieldChoice.latest),)
        case PrimaryKey(fields=fields):
            return (SingleValuedField((statement.kind, key_of(fields[0].container)), structure),)
        case ForeignKey(fields=fields, references=references):
            keys = (*(key_of(ref) for ref in fields), "->", *(key_of(ref) for ref in references))
            return (SingleValuedField((statement.kind, *keys), structure),)
        case DatasetIndex(fields=fields, name=name):
            return (SingleValuedField((statement.kind, key_of(fields[0].container), name), structure),)
        case ClassificationAssignment(classification=classification, target=target):
            return (SingleValuedField((statement.kind, key_of(classification), key_of(target)), meaning),)
        case Relationship(left=left, right=right):
            keys = (*(key_of(ref) for ref in left), "=", *(key_of(ref) for ref in right))
            return (SingleValuedField((statement.kind, *keys), structure),)
        case RuleScope(rule=rule, scope=scope, having_field=having_field):
            having = "" if having_field is None else having_field
            return (SingleValuedField((statement.kind, key_of(rule), key_of(scope), having), meaning),)
        case OpenFieldValue(element=element, field_name=field):
            return (SingleValuedField((statement.kind, key_of(element), field), meaning),)
        case OpenRelation(subject=subject, relation=relation, other=other):
            return (
                SingleValuedField((statement.kind, key_of(subject), relation, key_of(other)), meaning, content=wording),
            )
        case Name() | Access() | ConceptRelation() | ConceptCategory() | Formula() | Gap() | SameAs():
            return ()
        case _:
            assert_never(statement)


def in_field_order(supports: Iterable[Support], field: SingleValuedField) -> list[Support]:
    """
    The claims of one single-valued field, the claim whose value is selected first. Every claim that is not
    rejected competes. The single-value choice orders most fields. For the role and the authority of a person the
    standing claim comes first, the latest claim in force, then the other claims in force from the latest, then the
    stale claims from the latest.
    """
    match field.choice:
        case FieldChoice.precedence:
            return sorted(supports, key=lambda support: Precedence.of(support, field.order).steps)
        case FieldChoice.latest:
            latest_first = sorted(
                supports, key=lambda support: (support.claim.recorded, support.claim.id), reverse=True
            )
            return sorted(latest_first, key=lambda support: support.state is State.stale)
        case _:
            assert_never(field.choice)
