"""
The readers of sources and their versions. A reading records the version of each reader of its document, so a
build reads again what an older version read.

A version lives here, as the default of its field in `ReaderVersions`. The test of reader versions keeps the
digest of each reader's files for each of its versions. A change to a reader changes its digest, so that test
fails until the change gives the reader a new version here and a new digest line there, both in the same diff.
"""

from collections.abc import Sequence
from typing import assert_never

from pydantic import ConfigDict, PositiveInt

from agent_skills_mcp.atlas.sources import SourceKind
from agent_skills_mcp.atlas.units import Reader, ReaderName, ReaderVersion
from agent_skills_mcp.models.base import Model


class ReaderVersions(Model):
    """The current version of each reader."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    catalog_import: PositiveInt = 4
    extractor: PositiveInt = 6
    transcript_parser: PositiveInt = 6
    reasoner: PositiveInt = 1

    def current(self, reader: ReaderName) -> ReaderVersion:
        match reader:
            case ReaderName.catalog_import:
                version = self.catalog_import
            case ReaderName.extractor:
                version = self.extractor
            case ReaderName.transcript_parser:
                version = self.transcript_parser
            case ReaderName.reasoner:
                version = self.reasoner
            case _:
                assert_never(reader)
        return ReaderVersion(reader=reader, version=version)

    def readers_of(self, kind: str, reader: Reader) -> tuple[ReaderVersion, ...]:
        """
        The current readers of a document of the kind: the catalog import for a document that a script reads whole,
        the transcript parser and the extractor for a transcript, the extractor and the reasoner for a dataset
        rendering, the extractor for any other document.
        """
        match reader:
            case Reader.script:
                return (self.current(ReaderName.catalog_import),)
            case Reader.agent if kind == SourceKind.transcript:
                return (self.current(ReaderName.transcript_parser), self.current(ReaderName.extractor))
            case Reader.agent if kind == SourceKind.rendering:
                return (self.current(ReaderName.extractor), self.current(ReaderName.reasoner))
            case Reader.agent:
                return (self.current(ReaderName.extractor),)
            case _:
                assert_never(reader)

    def renewed(self, kind: str, reader: Reader, recorded: Sequence[ReaderVersion]) -> tuple[ReaderVersion, ...]:
        """
        The readers of a stored text read again: the current readers of its kind, each at its current version. The
        transcript parser keeps its recorded version: the store never holds the persons that the user gave for the
        labels at registration. It is left out when no reading recorded it.
        """
        parsed = {found.reader: found for found in recorded}

        def again(current: ReaderVersion) -> tuple[ReaderVersion, ...]:
            match current.reader:
                case ReaderName.catalog_import | ReaderName.extractor | ReaderName.reasoner:
                    return (current,)
                case ReaderName.transcript_parser:
                    return (parsed[current.reader],) if current.reader in parsed else ()
                case _:
                    assert_never(current.reader)

        return tuple(found for current in self.readers_of(kind, reader) for found in again(current))


def due_readers(recorded: Sequence[ReaderVersion], current: Sequence[ReaderVersion]) -> tuple[ReaderName, ...]:
    """The readers of `current` that read the document at an older version, or never read it."""
    before = {found.reader: found.version for found in recorded}
    return tuple(
        found.reader for found in current if found.reader not in before or before[found.reader] < found.version
    )
