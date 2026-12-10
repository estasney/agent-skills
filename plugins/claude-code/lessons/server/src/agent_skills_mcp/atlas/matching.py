"""
The judgments of the matcher: how two declared concepts relate. Each judgment becomes an inferred concept relation
that rests on the declaration of each concept.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Self, assert_never

from pydantic import AwareDatetime, Field, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, Text
from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import Agent, Claim, Inference, InferenceMethod
from agent_skills_mcp.atlas.merges import Merges
from agent_skills_mcp.atlas.refs import ConceptRef, key_of
from agent_skills_mcp.atlas.statements import ConceptRelation, ConceptRelationKind, SameAs


class MatchAnswer(StrEnum):
    """
    same: one concept under two names.
    narrower: subject is a kind of other.
    broader: other is a kind of subject.
    related: linked otherwise.
    attribute: subject is a property of other.
    distinct: not one concept.
    """

    same = "same"
    narrower = "narrower"
    broader = "broader"
    related = "related"
    attribute = "attribute"
    distinct = "distinct"


class MatchJudgment(AtlasRecord):
    """How two declared concepts relate, judged from their definitions."""

    subject: ConceptRef = Field(description="A declared concept. For attribute: the property.")
    other: ConceptRef = Field(description="Another declared concept.")
    answer: MatchAnswer
    reason: Text = Field(description="At most 15 words on why.")

    @model_validator(mode="after")
    def check_distinct(self) -> Self:
        if key_of(self.subject) == key_of(self.other):
            raise ValueError("subject and other must differ")
        return self


def match_statement(judgment: MatchJudgment) -> ConceptRelation:
    """
    The concept relation of a judgment. A relation without a direction goes from the end with the smaller key, so
    one pair gives one statement in either order.
    """
    first, second = sorted((judgment.subject, judgment.other), key=key_of)
    match judgment.answer:
        case MatchAnswer.same:
            subject, relation, other = first, ConceptRelationKind.same_as, second
        case MatchAnswer.related:
            subject, relation, other = first, ConceptRelationKind.related, second
        case MatchAnswer.distinct:
            subject, relation, other = first, ConceptRelationKind.distinct, second
        case MatchAnswer.narrower:
            subject, relation, other = judgment.subject, ConceptRelationKind.parent_concept, judgment.other
        case MatchAnswer.broader:
            subject, relation, other = judgment.other, ConceptRelationKind.parent_concept, judgment.subject
        case MatchAnswer.attribute:
            subject, relation, other = judgment.subject, ConceptRelationKind.attribute, judgment.other
        case _:
            assert_never(judgment.answer)
    return ConceptRelation(kind="concept_relation", subject=subject, relation=relation, other=other)


@dataclass(frozen=True)
class DeclaredConcept:
    """A concept declaration claim in force, as the basis rule reads it."""

    claim: ClaimId
    recorded: datetime
    definition: str | None


@dataclass(frozen=True)
class RejectedRelation:
    """A concept relation or same-as claim that a person rejected: its latest verdict is a person's rejection."""

    claim: ClaimId
    recorded: datetime
    statement: ConceptRelation | SameAs


@dataclass(frozen=True)
class HeldRelation:
    """A concept relation in force: its claim and the keys of its two ends."""

    claim: str
    subject: str
    other: str


@dataclass(frozen=True)
class MatchFacts:
    """What the checks of the judgments read of the store."""

    declarations: Mapping[str, Sequence[DeclaredConcept]]
    """By concept key: its concept declaration claims in force."""
    definitions: Mapping[str, str]
    """By concept key: the definition in force that `atlas_concept_matches` shows. Left out: no definition."""
    merges: Merges
    relations: Sequence[HeldRelation]
    """The concept relations in force that name a member of the group of a key of the judgments."""
    rejected: Sequence[RejectedRelation]
    """The concept relation and same-as claims that a person rejected and that name such a member."""


@dataclass
class Elements:
    """
    The element of each key during one input: the kept element of its group of merges, with the groups that the
    accepted `same` judgments of the input join.
    """

    merges: Merges
    joined: dict[str, str] = field(default_factory=dict[str, str])
    """By element: the element that an accepted `same` judgment joined it to."""

    def of(self, key: str) -> str:
        element = self.merges.kept(key)
        for _ in range(len(self.joined)):
            if element not in self.joined:
                break
            element = self.joined[element]
        return element

    def join(self, first: str, second: str) -> None:
        """One element for the groups of the two keys: the smaller element."""
        one, other = sorted((self.of(first), self.of(second)))
        if one != other:
            self.joined[other] = one


def states_judgment(statement: ConceptRelation | SameAs, judgment: MatchJudgment, elements: Elements) -> bool:
    """
    The statement is the relation that the judgment gives, of the same pair of elements. The order of the ends
    counts only for `narrower_than` and `attribute_of`. For the answer `same`, a same-as statement of the pair in
    either direction counts too.
    """
    wanted = match_statement(judgment)
    wanted_ends = (elements.of(key_of(wanted.subject)), elements.of(key_of(wanted.other)))
    merging = judgment.answer is MatchAnswer.same
    match statement:
        case ConceptRelation(subject=subject, relation=relation, other=other):
            ends = (elements.of(key_of(subject)), elements.of(key_of(other)))
            directed = wanted.relation in (ConceptRelationKind.parent_concept, ConceptRelationKind.attribute)
            same_ends = ends == wanted_ends if directed else set(ends) == set(wanted_ends)
            return relation == wanted.relation and same_ends
        case SameAs(merged=merged, kept=kept):
            return merging and {elements.of(key_of(merged)), elements.of(key_of(kept))} == set(wanted_ends)
        case _:
            assert_never(statement)


def basis_claim(declarations: Sequence[DeclaredConcept]) -> ClaimId:
    """
    The oldest declaration that gives a definition, by recorded time, then id. Without one, the oldest declaration.
    """
    ordered = sorted(declarations, key=lambda declared: (declared.recorded, declared.claim))
    return next((declared for declared in ordered if declared.definition is not None), ordered[0]).claim


def match_problems(
    judgment: MatchJudgment, facts: MatchFacts, elements: Elements, earlier: Sequence[MatchJudgment]
) -> list[str]:
    """
    The problems of one judgment, in the order of the checks. Each check but the first compares the elements of the
    keys, not the keys as written. `earlier`: the judgments before it in the input.
    """
    first, second = key_of(judgment.subject), key_of(judgment.other)
    pair = {elements.of(first), elements.of(second)}
    linked = [
        relation.claim
        for relation in facts.relations
        if {elements.of(relation.subject), elements.of(relation.other)} == pair
    ]
    problems = [f"{key} is not a declared concept" for key in (first, second) if not facts.declarations.get(key)]
    if len(pair) == 1:
        problems.append(f"{first} and {second} are one concept already")
    if linked:
        problems.append(f"a relation links {first} and {second} already: {', '.join(linked)}")
    if any({elements.of(key_of(other.subject)), elements.of(key_of(other.other))} == pair for other in earlier):
        problems.append(f"the pair {first} and {second} repeats")
    overruled = sorted(
        (rejected for rejected in facts.rejected if states_judgment(rejected.statement, judgment, elements)),
        key=lambda rejected: (rejected.recorded, rejected.claim),
    )
    if overruled:
        problems.append(
            f"a person rejected {overruled[0].claim}, which states this: give another answer or leave the pair out"
        )
    problems.extend(
        f"{key} has no definition, so the pair cannot be judged: leave the pair out"
        for key in (first, second)
        if facts.declarations.get(key) and key not in facts.definitions
    )
    return problems


def all_match_problems(judgments: Sequence[MatchJudgment], facts: MatchFacts) -> list[str]:
    """
    The problems of the judgments, in the order of the input, each with the position of its judgment. An earlier
    `same` judgment without a problem joins its two groups for the judgments after it.
    """
    elements = Elements(facts.merges)
    problems: list[str] = []
    for position, judgment in enumerate(judgments):
        found = match_problems(judgment, facts, elements, judgments[:position])
        problems.extend(f"judgments.{position}: {problem}" for problem in found)
        if not found and judgment.answer is MatchAnswer.same:
            elements.join(key_of(judgment.subject), key_of(judgment.other))
    return problems


def accept_matches(
    judgments: Sequence[MatchJudgment], facts: MatchFacts, producer: Agent, recorded: AwareDatetime
) -> Accepted | Refused:
    """
    The claim of each judgment, or every problem of every judgment: one problem refuses the whole input. A claim
    states the relation of its judgment and rests on the basis claim of each of the two concepts.
    """
    problems = all_match_problems(judgments, facts)
    if problems:
        return Refused(tuple(problems))
    return Accepted(
        tuple(
            Claim.record(
                match_statement(judgment),
                Inference(
                    kind="inference",
                    rests_on=tuple(
                        basis_claim(facts.declarations[key_of(ref)]) for ref in (judgment.subject, judgment.other)
                    ),
                    method=InferenceMethod.concept_match,
                    reason=judgment.reason,
                ),
                producer,
                recorded,
            )
            for judgment in judgments
        )
    )
