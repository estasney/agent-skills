"""The kind of a source, the orders of source kinds, and the standing of a person."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Self, assert_never

from agent_skills_mcp.atlas.base import ClaimId, OpenList, OtherName
from agent_skills_mcp.atlas.claims import Claim, Evidence, Inference, Passage, Report
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    Authority,
    AuthorityLevel,
    ClassificationAssignment,
    ConceptCategory,
    ConceptGlossary,
    ConceptRelation,
    DatasetIndex,
    Declaration,
    Derivation,
    Description,
    ForeignKey,
    Formula,
    Gap,
    KindOfSystem,
    Meaning,
    Name,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    Relationship,
    RuleScope,
    SameAs,
    Usage,
)


class SourceKind(StrEnum):
    """
    The kinds that the code knows. A kind is text from an open list: the store keeps any other kind as given.

    catalog: a catalog rows file, or a definition of a view or routine that a catalog import kept.
    code: a file of a codebase or of a system.
    document: written text, in a repository or registered as a source of its own.
    transcript: what people said, with each speaker as a role.
    rendering: a rendering of a dataset that the atlas wrote.
    """

    catalog = "catalog"
    code = "code"
    document = "document"
    transcript = "transcript"
    rendering = "rendering"


type SourceKindName = Annotated[SourceKind | OtherName, OpenList(SourceKind)]


class SourceOrder(StrEnum):
    """
    The order of source kinds that applies to a single-valued field: for structure or for meaning. Each order is a
    rule of precedence, not a measure of how likely a source is correct.
    """

    structure = "structure"
    meaning = "meaning"

    @property
    def kinds(self) -> tuple[SourceKind, ...]:
        """
        For structure: catalog, code, document, transcript, because a catalog records what exists. For meaning:
        document, transcript, catalog, code, because a document records what people mean.
        """
        match self:
            case SourceOrder.structure:
                return (SourceKind.catalog, SourceKind.code, SourceKind.document, SourceKind.transcript)
            case SourceOrder.meaning:
                return (SourceKind.document, SourceKind.transcript, SourceKind.catalog, SourceKind.code)
            case _:
                assert_never(self)


@dataclass(frozen=True, order=True)
class DocumentRevision:
    """One revision of a document: the key of a row of the document table."""

    document: str
    revision: str


@dataclass(frozen=True)
class StoredDocument:
    """What the store knows of one revision of a document for the export: its recorded kind."""

    document: str
    revision: str
    kind: str


@dataclass(frozen=True)
class StoredTurn:
    """A turn of a transcript revision: its lines and the key of the person who speaks in them."""

    document: str
    revision: str
    first_line: int
    last_line: int
    person: str


def speakers_in(evidence: Evidence, turns: Sequence[StoredTurn]) -> tuple[str, ...]:
    """
    The persons who speak in the lines of a passage, in order of their first turn there. A report, an inference, a
    passage of a document without turns and lines before the first turn have none.
    """
    match evidence:
        case Report() | Inference():
            return ()
        case Passage(document=document, revision=revision, first_line=first, last_line=last):
            return tuple(
                dict.fromkeys(
                    turn.person
                    for turn in turns
                    if turn.document == document
                    and turn.revision == revision
                    and turn.first_line <= last
                    and turn.last_line >= first
                )
            )
        case _:
            assert_never(evidence)


@dataclass(frozen=True)
class Stated[T]:
    """A value of a person and the claim that states it."""

    value: T
    claim: ClaimId


@dataclass(frozen=True)
class Standing:
    """
    The name, the role and the authority of a person, each from the latest claim in force that states it, if one
    does.
    """

    name: Stated[str] | None
    role: Stated[str] | None
    authority: Stated[AuthorityLevel] | None


def standings(claims: Iterable[Claim]) -> dict[str, Standing]:
    """
    By person key, the name, the role and the authority of each person that the claims give one: of the latest
    claim that states it, by recorded time, then by claim id. `claims` are the claims in force.
    """
    names: dict[str, Stated[str]] = {}
    roles: dict[str, Stated[str]] = {}
    authorities: dict[str, Stated[AuthorityLevel]] = {}
    for claim in sorted(claims, key=lambda claim: (claim.recorded, claim.id)):
        match claim.statement:
            case PersonDeclaration(ref=person, name=name):
                names[key_of(person)] = Stated(name, claim.id)
            case PersonRole(subject=person, role=role):
                roles[key_of(person)] = Stated(role, claim.id)
            case Authority(subject=person, authority=authority):
                authorities[key_of(person)] = Stated(authority, claim.id)
            case (
                Declaration()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | ConceptCategory()
                | Abbreviation()
                | Usage()
                | KindOfSystem()
                | Owner()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Relationship()
                | RuleScope()
                | Formula()
                | Gap()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                pass
            case _:
                assert_never(claim.statement)
    return {
        person: Standing(names.get(person), roles.get(person), authorities.get(person))
        for person in sorted(names | roles | authorities)
    }


@dataclass(frozen=True, order=True)
class SourcePlace:
    """
    Where the evidence of a claim stands in a source order, earlier first: a report, then the kinds that the order
    names in its order, then each kind that it does not name, then an inference. Kinds that the order does not name
    are equal. A statement that a source writes comes before one that the atlas infers from it.
    """

    after_report: bool
    inferred: bool
    unnamed: bool
    position: int | None
    """The place of a named kind in the order. None for a report and for a kind that the order does not name."""

    @classmethod
    def of(cls, kind: SourceKindName | None, order: SourceOrder) -> Self:
        """The place of a source kind in the order. A report has no kind. Another kind comes last."""
        match kind:
            case None:
                return cls(after_report=False, inferred=False, unnamed=False, position=None)
            case SourceKind() if kind in order.kinds:
                return cls(after_report=True, inferred=False, unnamed=False, position=order.kinds.index(kind))
            case SourceKind() | OtherName():
                return cls(after_report=True, inferred=False, unnamed=True, position=None)
            case _:
                assert_never(kind)


def kind_of_repo_file(document: str) -> SourceKind:
    """The kind of a file of a repository when it is read: document for written text, else code."""
    if PurePosixPath(document).suffix.casefold() in {".md", ".markdown", ".txt", ".rst", ".adoc"}:
        return SourceKind.document
    return SourceKind.code
