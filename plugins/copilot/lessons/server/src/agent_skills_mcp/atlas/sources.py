"""The kind of a source and its rank."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Self, assert_never

from agent_skills_mcp.atlas.claims import Passage, Report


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
