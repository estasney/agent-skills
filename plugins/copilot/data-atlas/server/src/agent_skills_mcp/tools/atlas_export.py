from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, assert_never

from fastmcp.tools import Tool, ToolResult
from pydantic import Field
from sqlalchemy import Engine

from agent_skills_mcp.atlas.apache.gaps import GapReport
from agent_skills_mcp.atlas.apache.mapping import NotExportedReason
from agent_skills_mcp.atlas.apache.store import Exported, export_store, write_archive
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, Failure
from agent_skills_mcp.atlas.boundary import Refused
from agent_skills_mcp.atlas.render import counted, describe, one_line
from agent_skills_mcp.atlas.store import (
    checkpoint,
    copy_store,
    read_tracked_paths,
    refuse_inside_source,
    unfinished_checkpoint_line,
)
from agent_skills_mcp.deps import GetReaderDep, GetServerSettingsDep, GetStorePathDep
from agent_skills_mcp.models.atlas import AnyProjectId
from agent_skills_mcp.models.base import AbsolutePath
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.text_tools import plain_tool
from agent_skills_mcp.tools.atlas_build import unknown_project
from agent_skills_mcp.tools.atlas_lookup import empty_atlas_refusal
from agent_skills_mcp.tools.atlas_track import Page, paged


def read_export(reader: Engine, release: AtlasRelease) -> Exported:
    """One reader transaction."""
    with reader.begin() as connection:
        return export_store(connection, release, CustomAttributeLimits())


def target_refusal(path: Path, store: Path) -> str | None:
    """The refusal of a file path to write whose folder does not exist, or that a tracked source holds."""
    if path.is_dir() or not path.parent.is_dir():
        return f"{path} is a folder, or its folder does not exist. Give the path of a file in a folder that exists."
    return refuse_inside_source(path, read_tracked_paths(store))


def describe_export(exported: Exported, path: str, listed: str, release: AtlasRelease) -> list[str]:
    export = exported.export
    types = Counter(entity.type_name for entity in export.entities)
    reasons = Counter(entry.reason for entry in export.not_exported)
    not_exported = ", ".join(f"{reason} {reasons[reason]}" for reason in NotExportedReason if reasons[reason])
    return [
        f"wrote {path}: Apache Atlas {release.version} archive, {len(export.entities)} entities, "
        f"{len(export.relationships)} relationships",
        f"entities: {', '.join(f'{name} {count}' for name, count in sorted(types.items()))}",
        f"statements: {len(export.exported)} exported, {len(export.not_exported)} not exported"
        + (f" ({not_exported})" if not_exported else ""),
        f"statements not exported, one JSON line each: {listed}",
        f"validation: {len(exported.failures)} failures; atlas_export_gaps lists them"
        if exported.failures
        else "validation: passed",
    ]


def failure_lines(failures: Sequence[Failure]) -> list[str]:
    return [f"  {failure.element} {failure.attribute}: {failure.kind}: {failure.detail}" for failure in failures]


def gap_lines(report: GapReport) -> list[str]:
    """Each part with a header line. A part with nothing to show is left out."""
    parts = [
        ("validation failures:", failure_lines(report.failures)),
        ("missing required fields:", failure_lines(report.missing_required)),
        (
            "recommended fields that elements lack:",
            [f"  {item.type_name} {item.attribute}: {item.lacking} of {item.total}" for item in report.lacking],
        ),
        ("datasets and fields without a term:", [f"  {key}" for key in report.assets_without_term]),
        ("terms without a dataset or field:", [f"  {key}" for key in report.terms_without_asset]),
        ("relational datasets without a primary key:", [f"  {key}" for key in report.tables_without_primary_key]),
        (
            "gaps in force:",
            [f"  {describe(stored.claim.statement)} | {stored.claim.id} {stored.state}" for stored in report.gaps],
        ),
        (
            "source parts not read:",
            [f"  {item.source} {item.part}: {item.status} {item.reason}" for item in report.unread],
        ),
        (
            "claims that this version does not recognize:",
            [f"  {claim.id} {claim.kind}: {one_line(claim.record)}" for claim in report.unrecognized],
        ),
        (
            "open names, where the known model has no type:",
            [f"  {item.form} {item.name}: {item.claims} claims in force" for item in report.open_names],
        ),
        (
            "cycles that the derivations form, each with the keys of its things:",
            [f"  {', '.join(cycle)}" for cycle in report.cycles],
        ),
        (
            "chains of homes that return to their start, each with the keys of its open elements:",
            [f"  {', '.join(cycle)}" for cycle in report.home_cycles],
        ),
        (
            "cycles of merges, each with the keys of its elements; the later merge of a person selects one direction:",
            [f"  {', '.join(cycle)}" for cycle in report.merge_cycles],
        ),
    ]
    lines = [line for header, shown in parts if shown for line in (header, *shown)]
    return lines or [
        "No gaps: the export passes validation and lacks no field, term, asset or trace, and every source part was read."
    ]


def default_export_name(project: str | None) -> str:
    """The file name of an archive without a path, in the folder of the store."""
    return f"{project}-atlas-export.zip" if project else "atlas-export.zip"


def written_export(path: Path, reader: Engine, store: Path) -> list[str] | Refused:
    """
    Write the archive at the path after a truncating checkpoint, and return its lines: the file and the counts,
    then a line when the log is not truncated. Refused: the path is no file in a folder outside every tracked
    source.
    """
    if (refusal := target_refusal(path, store)) is not None:
        return Refused((refusal,))
    truncated = checkpoint(store)
    release = AtlasRelease()
    exported = read_export(reader, release)
    listed = write_archive(exported, path)
    return [
        *describe_export(exported, str(path), str(listed), release),
        *(() if truncated else (unfinished_checkpoint_line(store),)),
    ]


@plain_tool
def atlas_export(
    path: Annotated[
        AbsolutePath | None,
        Field(
            description="Absolute path of the archive to write, such as /home/me/atlas-export.zip. Its folder must "
            "exist and be outside every tracked source. A file at the path is replaced. Optional: without it the "
            "archive goes beside the store."
        ),
    ] = None,
    project: AnyProjectId = None,
    reader: Engine = GetReaderDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    Write the atlas as an Apache Atlas export archive, and beside it, at the same path with `.not-exported.jsonl`
    added, each statement that is not in the archive with its reason. Without a path, the archive goes in the
    folder of the store, as `<project id>-atlas-export.zip`, or `atlas-export.zip` without a project. The same
    atlas gives the same bytes. Returns the counts of entities by type, relationships, exported statements and
    statements not exported by reason, and the number of validation failures, which atlas_export_gaps lists.
    Truncates the write-ahead log of the store first, and says so when another connection held it. Changes no
    record.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := empty_atlas_refusal(reader):
        return refusal
    match written_export(store.parent / default_export_name(project) if path is None else path, reader, store):
        case Refused(problems=problems):
            return ToolResult(content="\n".join(problems), is_error=True)
        case list() as lines:
            return ToolResult(content="\n".join(lines))
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_copy(
    path: Annotated[
        AbsolutePath,
        Field(
            description="Absolute path of the copy to write, such as /home/me/atlas-copy.sqlite. Its folder must "
            "exist and be outside every tracked source. No file may be at the path."
        ),
    ],
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    Write the whole store as one SQLite file, as it is at one moment while other connections write. Any SQLite
    client reads it, and this server opens it as a store. The search index is not in it: a server that opens it
    builds the index again. Returns the file, its size and its count of claims. Changes no record.
    """
    if (refusal := target_refusal(path, store)) is not None:
        return ToolResult(content=refusal, is_error=True)
    if path.exists():
        return ToolResult(content=f"{path} exists. Give the path of a file that does not exist.", is_error=True)
    copied = copy_store(store, path)
    return ToolResult(content=f"wrote {copied.path}: {counted(copied.size, 'byte')}, {counted(copied.claims, 'claim')}")


@plain_tool
def atlas_export_gaps(
    page: Page = 1,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    What the atlas lacks for an Apache Atlas export, in parts: validation failures and missing required fields,
    each as `element attribute: problem`; recommended fields with how many elements of a type lack each; datasets
    and fields without a term; terms without a dataset or field; datasets of a relational database without a
    primary key; the gap statements in force, where a trace stops; the parts of tracked sources that their latest
    read skipped or failed, each with its reason; the claims that this version does not recognize, each with its
    kind and stored record; each kind name of an open element or relation and each open field name, with its
    count of claims in force, where the known model has no type; each cycle that the derivations in force form,
    once, with the keys of its things; and each chain of homes of open elements that returns to its start, once,
    with the keys of its elements. A part with nothing to show is left out. One page fits one tool result: read every page. Writes nothing.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := empty_atlas_refusal(reader):
        return refusal
    return paged(gap_lines(read_export(reader, AtlasRelease()).gaps), page, settings)


ATLAS_EXPORT_TOOLS: list[Tool] = [atlas_export, atlas_export_gaps, atlas_copy]
