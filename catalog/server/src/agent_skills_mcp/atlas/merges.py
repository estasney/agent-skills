"""
The merges of elements: which element each same-as statement in force keeps, by one exact rule. No record changes:
the lookups and the export resolve each key through the merges when they read the store.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum
from typing import assert_never

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, OtherName
from agent_skills_mcp.atlas.claims import Claim
from agent_skills_mcp.atlas.merge_kinds import kind_conflict, merge_kind
from agent_skills_mcp.atlas.precedence import Precedence
from agent_skills_mcp.atlas.refs import (
    CategoryRef,
    ClassificationRef,
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    GlossaryRef,
    NamespaceRef,
    OpenRef,
    PersonRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
    key_of,
    stored_ref,
)
from agent_skills_mcp.atlas.statements import (
    AnyStatement,
    ConceptRelation,
    ConceptRelationKind,
    Declaration,
    SameAs,
    declared_by,
)


@dataclass(frozen=True)
class MergeStatement:
    """A same-as statement in force, with its place in the usual order of statements."""

    claim: ClaimId
    merged: str
    kept: str
    precedence: Precedence
    """By the single-value choice with the source order for meaning."""


@dataclass(frozen=True)
class MergedElement:
    """What the choice of the kept element reads of one declared element that a same-as statement names."""

    ref: Ref
    declared: datetime
    """The recorded time of its earliest declaration in force."""


@dataclass(frozen=True)
class RejectedMerge:
    """The two elements of a rejected same-as statement, in either direction, and when it was rejected."""

    pair: frozenset[str]
    rejected: datetime
    """The recorded time of the verdict that rejects it."""


class MergeBlock(StrEnum):
    """
    Why a same-as statement in force joins nothing.
    two_known_kinds: the merge would make one element of two known kinds.
    known_word_of_another_kind: the kind name of an open element stands for another kind than another element.
    rejected_merge: a rejected same-as statement keeps two elements of the two groups apart.
    classifications: a classification is never merged.
    """

    two_known_kinds = "two_known_kinds"
    known_word_of_another_kind = "known_word_of_another_kind"
    rejected_merge = "rejected_merge"
    classifications = "classifications"


@dataclass(frozen=True)
class Undeclared:
    """A same-as statement that names an element that no declaration in force holds."""

    missing: tuple[str, ...]


@dataclass(frozen=True)
class Blocked:
    """A same-as statement whose two elements the rule keeps apart."""

    why: MergeBlock


@dataclass(frozen=True)
class Merges:
    """
    By merged key, the kept key of its group. By kept key, the members of its group and the same-as claims that join
    it. By claim, each same-as statement in force that joins nothing, with why.
    """

    kept_of: Mapping[str, str]
    members: Mapping[str, tuple[str, ...]]
    """By kept key: the kept key, then each element merged into it, in key order."""
    joined_by: Mapping[str, tuple[ClaimId, ...]]
    not_joined: Mapping[ClaimId, Undeclared | Blocked]

    def kept(self, key: str) -> str:
        """The kept element of the group of the key: the key itself when no merge holds it."""
        return self.kept_of.get(key, key)

    def group(self, key: str) -> tuple[str, ...]:
        """The kept element of the group of the key, then each element merged into it, in key order."""
        kept = self.kept(key)
        return self.members.get(kept, (kept,))


def no_merges() -> Merges:
    return Merges(kept_of={}, members={}, joined_by={}, not_joined={})


def resolve_merges(
    statements: Iterable[MergeStatement], elements: Mapping[str, MergedElement], rejected: Iterable[RejectedMerge]
) -> Merges:
    """
    Groups: the same-as statements in force join their elements, in the usual order of statements. A statement joins
    nothing when it names an element that is not declared, when it names a classification, when the elements of the
    two groups could not be one element by the rule of kinds, or when a rejected merge names one element of each
    group. A rejected merge keeps its pair apart until a person states a merge of that same pair after the rejection.

    The kept element of a group: the direction of a merge that a person stated first, then a known element before an
    open one, then the earliest declaration, then the smallest key. Of two merges that a person stated and that close
    a cycle, the later one decides the direction.
    """
    ordered = sorted(statements, key=lambda statement: statement.precedence.steps)
    apart = [
        merge.pair
        for merge in rejected
        if not any(
            statement.precedence.by_person
            and frozenset((statement.merged, statement.kept)) == merge.pair
            and statement.precedence.recorded > merge.rejected
            for statement in ordered
        )
    ]
    leader: dict[str, str] = {}
    held: dict[str, set[str]] = {}

    def leader_of(key: str) -> str:
        while leader.get(key, key) != key:
            key = leader[key]
        return key

    joined: list[MergeStatement] = []
    not_joined: dict[ClaimId, Undeclared | Blocked] = {}
    for statement in ordered:
        missing = tuple(key for key in (statement.merged, statement.kept) if key not in elements)
        if missing:
            not_joined[statement.claim] = Undeclared(missing)
            continue
        ends = (elements[statement.merged].ref, elements[statement.kept].ref)
        if any(merge_kind(ref).kind == "classification" for ref in ends):
            not_joined[statement.claim] = Blocked(MergeBlock.classifications)
            continue
        one, other = leader_of(statement.merged), leader_of(statement.kept)
        if one != other:
            first = held.get(one, {one})
            second = held.get(other, {other})
            conflict = kind_conflict(elements[key].ref for key in first | second)
            if conflict is not None:
                not_joined[statement.claim] = Blocked(MergeBlock(conflict.value))
                continue
            if any(len(pair & first) == 1 and len(pair & second) == 1 for pair in apart):
                not_joined[statement.claim] = Blocked(MergeBlock.rejected_merge)
                continue
            leader[one] = other
            held[other] = first | second
            held.pop(one, None)
        joined.append(statement)

    directed: dict[str, str] = {}
    by_person = [statement for statement in joined if statement.precedence.by_person]
    for statement in sorted(
        by_person, key=lambda statement: (statement.precedence.recorded, statement.claim), reverse=True
    ):
        if statement.merged in directed:
            continue
        reached = statement.kept
        while reached in directed:
            reached = directed[reached]
        if reached != statement.merged:
            directed[statement.merged] = statement.kept

    chosen_by_person = set(directed.values())
    kept_of: dict[str, str] = {}
    members: dict[str, tuple[str, ...]] = {}
    joined_by: dict[str, tuple[ClaimId, ...]] = {}
    for root, keys in held.items():
        kept = min(
            (key for key in keys if key not in directed),
            key=lambda key: (
                key not in chosen_by_person,
                merge_kind(elements[key].ref).open,
                elements[key].declared,
                key,
            ),
        )
        merged = sorted(key for key in keys if key != kept)
        kept_of.update(dict.fromkeys(merged, kept))
        members[kept] = (kept, *merged)
        joined_by[kept] = tuple(sorted(statement.claim for statement in joined if leader_of(statement.merged) == root))
    return Merges(kept_of=kept_of, members=members, joined_by=joined_by, not_joined=not_joined)


def merge_ends(statement: AnyStatement) -> tuple[Ref, Ref] | None:
    """
    The merged and the kept element of a same-as statement. A concept relation of the kind `same_as` merges its
    subject into its other. None for every other statement.
    """
    match statement:
        case SameAs(merged=merged, kept=kept):
            return merged, kept
        case ConceptRelation(subject=subject, relation=ConceptRelationKind.same_as, other=other):
            return subject, other
        case AtlasRecord():
            return None
        case _ as unreachable:
            assert_never(unreachable)


type StatementValue = AtlasRecord | OtherName | Enum | tuple[StatementValue, ...] | str | int | float | bool | None
"""A value that a field of a statement holds."""


def kept_value(value: StatementValue, merges: Merges) -> StatementValue:
    """The value with each reference to a merged element replaced by its kept element, at any depth."""
    match value:
        case (
            SystemRef()
            | CodebaseRef()
            | NamespaceRef()
            | DatasetRef()
            | FieldRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | OpenRef()
        ):
            key = key_of(value)
            return value if merges.kept(key) == key else stored_ref(merges.kept(key))
        case AtlasRecord():
            fields = type(value).model_fields
            return value.model_copy(update={name: kept_value(getattr(value, name), merges) for name in fields})
        case tuple():
            return tuple(kept_value(item, merges) for item in value)
        case OtherName() | Enum() | str() | int() | float() | None:
            return value
        case _ as unreachable:
            assert_never(unreachable)


def kept_statement(statement: AnyStatement, merges: Merges) -> AnyStatement:
    """
    The statement as it reads for the kept elements: each element that it names in its kept element. A declaration
    keeps the key that it declares, and a same-as statement keeps both of its ends: each says which key it is about.
    """
    if merge_ends(statement) is not None or declared_by(statement) is not None:
        return statement
    return statement.model_copy(
        update={name: kept_value(getattr(statement, name), merges) for name in type(statement).model_fields}
    )


def merges_among(claims: Iterable[tuple[Claim, Precedence]], rejected: Iterable[RejectedMerge]) -> Merges:
    """
    The merges of the claims in force, each with its place in the usual order, and of the rejected merges: what the
    index reads from its tables, read from the claims themselves.
    """
    held = list(claims)
    statements = [
        MergeStatement(claim=claim.id, merged=key_of(ends[0]), kept=key_of(ends[1]), precedence=precedence)
        for claim, precedence in held
        if (ends := merge_ends(claim.statement)) is not None
    ]
    elements: dict[str, MergedElement] = {}
    for claim, _ in held:
        match claim.statement:
            case Declaration(ref=ref):
                earlier = elements.get(key_of(ref))
                if earlier is None or claim.recorded < earlier.declared:
                    elements[key_of(ref)] = MergedElement(ref=ref, declared=claim.recorded)
            case AtlasRecord():
                pass
            case _ as unreachable:
                assert_never(unreachable)
    return resolve_merges(statements, elements, rejected)
