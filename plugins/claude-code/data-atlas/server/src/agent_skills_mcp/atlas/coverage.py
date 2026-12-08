"""What a read of a tracked source covered: each part read, skipped with a reason, or failed with a reason."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import assert_never

from sqlalchemy import Connection, delete, insert, select

from agent_skills_mcp.atlas import orm


class CoverageStatus(StrEnum):
    read = "read"
    skipped = "skipped"
    failed = "failed"


class SkipReason(StrEnum):
    """
    Why a build does not read a part.

    excluded: a folder whose name is on the list of excluded directories or starts with `.`.
    ignored: a file or folder that git, or a .gitignore file, ignores.
    not_selected: a file that no chosen file pattern of its repository names.
    """

    excluded = "excluded"
    ignored = "ignored"
    not_selected = "not_selected"


class FailReason(StrEnum):
    """
    Why a build that tried to read a part could not.

    not_text: the file holds a zero byte or is not UTF-8.
    unreadable: the system refused to read the file.
    missing: the tracked file is not there.
    refused: the catalog import refused the rows file.
    """

    not_text = "not_text"
    unreadable = "unreadable"
    missing = "missing"
    refused = "refused"


@dataclass(frozen=True)
class PartRead:
    part: str


@dataclass(frozen=True)
class PartSkipped:
    part: str
    reason: SkipReason


@dataclass(frozen=True)
class PartFailed:
    part: str
    reason: FailReason


type CoveredPart = PartRead | PartSkipped | PartFailed


@dataclass(frozen=True)
class Survey:
    """
    The files below a folder outside excluded, dot and ignored folders, the excluded and dot folders that the walk
    did not enter, and the folders and files that git or a .gitignore file ignores. Paths are relative.
    """

    files: tuple[PurePosixPath, ...]
    excluded: tuple[PurePosixPath, ...]
    ignored_folders: tuple[PurePosixPath, ...]
    ignored_files: tuple[PurePosixPath, ...]


def surveyed_parts(source: str, survey: Survey, attempted: Mapping[str, PartRead | PartFailed]) -> list[CoveredPart]:
    """
    Every part of a source below a folder, in part order: each file that the build tried to read with its outcome,
    each other file of the survey as not selected, each excluded folder as excluded, each ignored folder and file
    as ignored. A folder's part ends with `/`. A file is named as its document: the source key, `/` and its path.
    """
    named = {f"{source}/{path.as_posix()}": path for path in survey.files}
    parts: list[CoveredPart] = [
        *attempted.values(),
        *(PartSkipped(document, SkipReason.not_selected) for document in named if document not in attempted),
        *(PartSkipped(f"{source}/{path.as_posix()}/", SkipReason.excluded) for path in survey.excluded),
        *(PartSkipped(f"{source}/{path.as_posix()}/", SkipReason.ignored) for path in survey.ignored_folders),
        *(PartSkipped(f"{source}/{path.as_posix()}", SkipReason.ignored) for path in survey.ignored_files),
    ]
    return sorted(parts, key=lambda covered: covered.part)


def status_of(covered: CoveredPart) -> tuple[CoverageStatus, str | None]:
    match covered:
        case PartRead():
            return CoverageStatus.read, None
        case PartSkipped(reason=reason):
            return CoverageStatus.skipped, reason.value
        case PartFailed(reason=reason):
            return CoverageStatus.failed, reason.value
        case _:
            assert_never(covered)


def parse_part(part: str, status: str, reason: str | None) -> CoveredPart:
    match CoverageStatus(status), reason:
        case CoverageStatus.read, None:
            return PartRead(part)
        case CoverageStatus.skipped, str():
            return PartSkipped(part, SkipReason(reason))
        case CoverageStatus.failed, str():
            return PartFailed(part, FailReason(reason))
        case _:
            raise ValueError(f"the coverage of {part} has the status {status} and the reason {reason}")


def write_coverage(connection: Connection, project: str, source: str, parts: Iterable[CoveredPart]) -> None:
    """Replace the coverage of the source with the parts of its latest read."""
    connection.execute(delete(orm.Coverage).where(orm.Coverage.project == project, orm.Coverage.source == source))
    rows: list[dict[str, str | None]] = []
    for covered in parts:
        status, reason = status_of(covered)
        rows.append({"project": project, "source": source, "part": covered.part, "status": status, "reason": reason})
    if rows:
        connection.execute(insert(orm.Coverage), rows)


@dataclass(frozen=True)
class SourceCoverage:
    """The parts of one tracked source at its latest read, in part order."""

    source: str
    parts: tuple[CoveredPart, ...]


def read_coverage(connection: Connection, project: str | None, sources: Sequence[str] | None) -> list[SourceCoverage]:
    """
    The coverage of each source, in source order: of one project, or of every project when `project` is None; of
    the given sources, or of all.
    """
    query = select(orm.Coverage.source, orm.Coverage.part, orm.Coverage.status, orm.Coverage.reason).order_by(
        orm.Coverage.source, orm.Coverage.part
    )
    if project is not None:
        query = query.where(orm.Coverage.project == project)
    if sources is not None:
        query = query.where(orm.Coverage.source.in_(sources))
    found: dict[str, list[CoveredPart]] = {}
    for source, part, status, reason in connection.execute(query):
        covered = parse_part(part, status, reason)
        if covered not in found.setdefault(source, []):
            found[source].append(covered)
    return [SourceCoverage(source, tuple(parts)) for source, parts in found.items()]
