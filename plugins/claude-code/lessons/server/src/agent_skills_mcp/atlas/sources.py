"""The kind of a source and its rank, as far as the store tells them today."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Self, assert_never

from agent_skills_mcp.atlas.claims import Passage, Report
from agent_skills_mcp.atlas.units import Reader


class SourceKind(StrEnum):
    """
    catalog: a catalog rows file, or a definition of a view or routine that a catalog import kept.
    code: a file of a codebase or of a system.
    document: such a file whose suffix marks written text.
    rendering: a rendering of a dataset that the atlas wrote.
    """

    catalog = "catalog"
    code = "code"
    document = "document"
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
    """What the store knows of one revision of a document: its reader and the key of the thing it is about."""

    document: str
    revision: str
    reader: Reader
    about: str

    @property
    def kind(self) -> SourceKind:
        if self.reader is Reader.script or self.document.startswith("catalog/"):
            return SourceKind.catalog
        if self.document == self.about and self.about.startswith("dataset:"):
            return SourceKind.rendering
        if PurePosixPath(self.document).suffix.casefold() in {".md", ".markdown", ".txt", ".rst", ".adoc"}:
            return SourceKind.document
        return SourceKind.code


@dataclass(frozen=True)
class Rank:
    """
    The rank of a source for one field. A smaller number ranks first. A report has rank 0. A kind without a rank
    has no number and the lowest rank.
    """

    number: int | None

    @classmethod
    def of(cls, evidence: Passage | Report, kinds: Mapping[DocumentRevision, SourceKind], applies: RankKind) -> Self:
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


def ranked(kind: SourceKind, applies: RankKind) -> int | None:
    """The rank of a source kind for structure or for meaning, as the table of model.md gives it."""
    match kind:
        case SourceKind.catalog:
            structure, meaning = 1, 3
        case SourceKind.code:
            structure, meaning = 2, 4
        case SourceKind.document:
            structure, meaning = 3, 1
        case SourceKind.rendering:
            structure, meaning = None, None
        case _:
            assert_never(kind)
    match applies:
        case RankKind.structure:
            return structure
        case RankKind.meaning:
            return meaning
        case _:
            assert_never(applies)
