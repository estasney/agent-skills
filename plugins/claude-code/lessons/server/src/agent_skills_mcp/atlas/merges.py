"""
The merges of elements: which element each same-as statement in force keeps, by one exact rule. No record changes:
the lookups and the export resolve each key through the merges when they read the store.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import assert_never

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId
from agent_skills_mcp.atlas.claims import Claim
from agent_skills_mcp.atlas.precedence import Precedence
from agent_skills_mcp.atlas.refs import Ref, key_of
from agent_skills_mcp.atlas.statements import (
    AnyStatement,
    ConceptRelation,
    ConceptRelationKind,
    Declaration,
    SameAs,
    declaration_kind,
    declared_by,
    mentioned_by,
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

    key: str
    known_kind: str | None
    """None for an open element."""
    mentions: int
    """The statements in force that mention the element, apart from the same-as statements."""
    declared: datetime
    """The recorded time of its earliest declaration in force."""


@dataclass(frozen=True)
class Merges:
    """By merged key, the kept key of its group, and by kept key, the same-as claims that join the group."""

    kept_of: Mapping[str, str]
    joined_by: Mapping[str, tuple[ClaimId, ...]]

    def kept(self, key: str) -> str:
        """The kept element of the group of the key: the key itself when no merge holds it."""
        return self.kept_of.get(key, key)

    def group(self, key: str) -> tuple[str, ...]:
        """The kept element of the group of the key, then each element merged into it, in key order."""
        kept = self.kept(key)
        return (kept, *sorted(merged for merged, into in self.kept_of.items() if into == kept))


def resolve_merges(statements: Iterable[MergeStatement], elements: Mapping[str, MergedElement]) -> Merges:
    """
    Groups: the same-as statements in force join their elements, in the usual order of statements. A statement that
    names an element that is not declared joins nothing. A statement that would join two elements of two known kinds
    in one group joins nothing: one is an open element only when the other is the kind that it stands for.

    The kept element of a group: a user decision first, then a known element before an open one, then the element
    that more statements in force mention, then the earliest declaration, then the smallest key. A merge that a person
    stated keeps its direction. Of two such merges that close a cycle, the later one in the usual order has no
    direction.
    """
    ordered = sorted(statements, key=lambda statement: statement.precedence.steps)
    leader: dict[str, str] = {}

    def leader_of(key: str) -> str:
        while leader.get(key, key) != key:
            key = leader[key]
        return key

    kinds: dict[str, str | None] = {}
    joined: list[MergeStatement] = []
    for statement in ordered:
        if statement.merged not in elements or statement.kept not in elements:
            continue
        one, other = leader_of(statement.merged), leader_of(statement.kept)
        if one != other:
            one_kind = kinds.get(one, elements[one].known_kind)
            other_kind = kinds.get(other, elements[other].known_kind)
            if one_kind is not None and other_kind is not None and one_kind != other_kind:
                continue
            leader[one] = other
            kinds[other] = one_kind if other_kind is None else other_kind
        joined.append(statement)

    directed: dict[str, str] = {}
    for statement in joined:
        if not statement.precedence.by_person or statement.merged in directed:
            continue
        reached = statement.kept
        while reached in directed:
            reached = directed[reached]
        if reached != statement.merged:
            directed[statement.merged] = statement.kept

    members: dict[str, list[str]] = {}
    for key in {key for statement in joined for key in (statement.merged, statement.kept)}:
        members.setdefault(leader_of(key), []).append(key)
    chosen_by_person = set(directed.values())
    kept_of: dict[str, str] = {}
    joined_by: dict[str, tuple[ClaimId, ...]] = {}
    for root, keys in members.items():
        kept = min(
            (key for key in keys if key not in directed),
            key=lambda key: (
                key not in chosen_by_person,
                elements[key].known_kind is None,
                -elements[key].mentions,
                elements[key].declared,
                key,
            ),
        )
        kept_of.update({key: kept for key in keys if key != kept})
        joined_by[kept] = tuple(sorted(statement.claim for statement in joined if leader_of(statement.merged) == root))
    return Merges(kept_of=kept_of, joined_by=joined_by)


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


def merges_among(claims: Iterable[tuple[Claim, Precedence]]) -> Merges:
    """
    The merges of the claims in force, each with its place in the usual order: what the index reads from its tables,
    read from the claims themselves. A declaration is about its element. Every other statement is about the
    elements that it mentions.
    """
    held = list(claims)
    statements = [
        MergeStatement(claim=claim.id, merged=key_of(ends[0]), kept=key_of(ends[1]), precedence=precedence)
        for claim, precedence in held
        if (ends := merge_ends(claim.statement)) is not None
    ]
    merging = {statement.claim for statement in statements}
    mentions: Counter[str] = Counter()
    declared: dict[str, tuple[str | None, datetime]] = {}
    for claim, _ in held:
        if claim.id in merging:
            continue
        match claim.statement:
            case Declaration(ref=ref):
                kind = declaration_kind(ref)
                known_kind = None if kind == "open_element" else kind
                earliest = declared.get(key_of(ref), (known_kind, claim.recorded))[1]
                declared[key_of(ref)] = (known_kind, min(earliest, claim.recorded))
            case AtlasRecord():
                pass
            case _ as unreachable:
                assert_never(unreachable)
        declared_ref = declared_by(claim.statement)
        about = mentioned_by(claim.statement) if declared_ref is None else (declared_ref,)
        mentions.update({key_of(ref) for ref in about})
    elements = {
        key: MergedElement(key=key, known_kind=known_kind, mentions=mentions[key], declared=recorded)
        for key, (known_kind, recorded) in declared.items()
    }
    return resolve_merges(statements, elements)
