import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from pydantic import ConfigDict, PositiveInt

from agent_skills_mcp.models.base import Model


@dataclass(frozen=True)
class Window:
    """Numbered lines of one document revision."""

    document: str
    revision: str
    first_line: int
    last_line: int


@dataclass(frozen=True)
class SourceUnit:
    """Lines given to an agent."""

    document: str
    revision: str
    first_line: int
    lines: tuple[str, ...]

    @property
    def last_line(self) -> int:
        return self.first_line + len(self.lines) - 1

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def window(self) -> Window:
        """Lines without text."""
        return Window(
            document=self.document, revision=self.revision, first_line=self.first_line, last_line=self.last_line
        )


def document_revision(text: str) -> str:
    """Text hash."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Reader(StrEnum):
    """Who extracts the claims of a document."""

    agent = "agent"
    script = "script"


class ReaderName(StrEnum):
    """
    catalog_import: the script that turns a catalog rows file into claims.
    extractor: the prompt of the agent that extracts the claims of a unit.
    transcript_parser: the script that replaces the speaker labels of a transcript with roles.
    reasoner: the prompt of the agent that infers statements about a dataset from the claims about it.
    """

    catalog_import = "catalog-import"
    extractor = "atlas-extractor"
    transcript_parser = "transcript-parser"
    reasoner = "atlas-reasoner"


class ReaderVersion(Model):
    """One reader at one version."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reader: ReaderName
    version: PositiveInt


@dataclass(frozen=True)
class DocumentText:
    """
    The text of one revision of a document, the key of the thing it is about, its source kind, who extracts its
    claims, and the version of each reader of it.
    """

    document: str
    text: str
    about: str
    kind: str
    reader: Reader
    readers: tuple[ReaderVersion, ...]

    @property
    def revision(self) -> str:
        return document_revision(self.text)


def numbered_lines(text: str) -> list[str]:
    """LF only. Strip CR."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


def names_identifier(lines: Sequence[str], identifier: str) -> bool:
    """A line holds the identifier as a whole word: no letter, digit or underscore touches it."""
    whole = re.compile(rf"(?<!\w){re.escape(identifier)}(?!\w)")
    return any(whole.search(line) for line in lines)
