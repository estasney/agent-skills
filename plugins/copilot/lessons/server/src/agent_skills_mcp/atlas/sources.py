"""The kind of a source and its rank."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Self, assert_never

from agent_skills_mcp.atlas.claims import Claim, Passage, Report
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import Authority, AuthorityLevel, PersonRole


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


class RankKind(StrEnum):
    """Which rank of a source applies to a field: for structure or for meaning."""

    structure = "structure"
    meaning = "meaning"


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


def speakers_in(evidence: Passage | Report, turns: Sequence[StoredTurn]) -> tuple[str, ...]:
    """
    The persons who speak in the lines of a passage, in order of their first turn there. A report, a passage of a
    document without turns and lines before the first turn have none.
    """
    match evidence:
        case Report():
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
class Standing:
    """The role and the authority of a person, each from the latest claim in force that states it, if one does."""

    role: str | None
    authority: AuthorityLevel | None


def standings(claims: Iterable[Claim]) -> dict[str, Standing]:
    """
    By person key, the role and the authority of each person that the claims give one: of the latest claim that
    states it, by recorded time, then by claim id. `claims` are the claims in force.
    """
    ordered = sorted(claims, key=lambda claim: (claim.recorded, claim.id))
    roles = {
        key_of(claim.statement.subject): claim.statement.role
        for claim in ordered
        if isinstance(claim.statement, PersonRole)
    }
    authorities = {
        key_of(claim.statement.subject): claim.statement.authority
        for claim in ordered
        if isinstance(claim.statement, Authority)
    }
    return {person: Standing(roles.get(person), authorities.get(person)) for person in sorted(roles | authorities)}


def credence(speakers: Sequence[str], authorities: Mapping[str, AuthorityLevel]) -> int:
    """
    The authority step of the single-value choice, smaller first: authoritative 0, informed 1, unknown 2. A passage
    with several speakers takes the lowest authority among them; evidence without a speaker counts as unknown.
    """

    def step(level: AuthorityLevel) -> int:
        match level:
            case AuthorityLevel.authoritative:
                return 0
            case AuthorityLevel.informed:
                return 1
            case AuthorityLevel.unknown:
                return 2
            case _:
                assert_never(level)

    if not speakers:
        return step(AuthorityLevel.unknown)
    return max(step(authorities.get(person, AuthorityLevel.unknown)) for person in speakers)


@dataclass(frozen=True)
class Rank:
    """
    The rank of a source for one field. A smaller number ranks first. A report has rank 0. A kind without a rank
    has no number and the lowest rank.
    """

    number: int | None

    @classmethod
    def of(cls, evidence: Passage | Report, kinds: Mapping[DocumentRevision, str], applies: RankKind) -> Self:
        match evidence:
            case Report():
                return cls(number=0)
            case Passage(document=document, revision=revision):
                return cls(number=ranked(kinds[DocumentRevision(document, revision)], applies))
            case _:
                assert_never(evidence)

    def __lt__(self, other: Self) -> bool:
        if self.number is None:
            return False
        if other.number is None:
            return True
        return self.number < other.number


def ranked(kind: str, applies: RankKind) -> int | None:
    """The rank of a source kind for structure or for meaning, as the table of model.md gives it. None: no rank."""
    match kind:
        case SourceKind.catalog:
            structure, meaning = 1, 3
        case SourceKind.code:
            structure, meaning = 2, 4
        case SourceKind.document:
            structure, meaning = 3, 1
        case SourceKind.transcript:
            structure, meaning = 4, 2
        case SourceKind.rendering:
            return None
        case _:
            # A kind from the open list that the code does not know.
            return None
    match applies:
        case RankKind.structure:
            return structure
        case RankKind.meaning:
            return meaning
        case _:
            assert_never(applies)


def kind_of_repo_file(document: str) -> SourceKind:
    """The kind of a file of a repository when it is read: document for written text, else code."""
    if PurePosixPath(document).suffix.casefold() in {".md", ".markdown", ".txt", ".rst", ".adoc"}:
        return SourceKind.document
    return SourceKind.code
