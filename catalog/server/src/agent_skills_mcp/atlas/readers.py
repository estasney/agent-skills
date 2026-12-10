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

from agent_skills_mcp.atlas.units import Reader, ReaderName, ReaderVersion
from agent_skills_mcp.models.base import Model


class ReaderVersions(Model):
    """The current version of each reader."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    catalog_import: PositiveInt = 5
    extractor: PositiveInt = 12
    reasoner: PositiveInt = 4
    """
    The version of the prompt of the reasoner agent. The reasoner reads no document: an infer task records the
    version that planned it, and a new version plans the infer tasks again.
    """

    def current(self, reader: ReaderName) -> ReaderVersion:
        match reader:
            case ReaderName.catalog_import:
                version = self.catalog_import
            case ReaderName.extractor:
                version = self.extractor
            case _:
                assert_never(reader)
        return ReaderVersion(reader=reader, version=version)

    def readers_of(self, reader: Reader) -> tuple[ReaderVersion, ...]:
        """
        The current readers of a document: the catalog import for a document that a script reads whole, the
        extractor for any other document, of any kind.
        """
        match reader:
            case Reader.script:
                return (self.current(ReaderName.catalog_import),)
            case Reader.agent:
                return (self.current(ReaderName.extractor),)
            case _:
                assert_never(reader)


def due_readers(recorded: Sequence[ReaderVersion], current: Sequence[ReaderVersion]) -> tuple[ReaderName, ...]:
    """The readers of `current` that read the document at an older version, or never read it."""
    before = {found.reader: found.version for found in recorded}
    return tuple(
        found.reader for found in current if found.reader not in before or before[found.reader] < found.version
    )
