from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, assert_never

from fastmcp.tools import Tool, ToolResult
from pydantic import Field
from sqlalchemy import Engine

from agent_skills_mcp.atlas.boundary import Refused
from agent_skills_mcp.atlas.claims import State
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.search import ThingIndex
from agent_skills_mcp.atlas.service import (
    AtlasService,
    CatalogImported,
    MissingRowsFile,
    RepoEstimate,
    SourcesAdded,
    TrackedRead,
)
from agent_skills_mcp.atlas.tracking import FileCount, TrackedItem
from agent_skills_mcp.deps import GetServerSettingsDep, GetThingIndexDep, GetWriterDep
from agent_skills_mcp.models.atlas import AbsolutePath, GlobPattern, ProjectId
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.text_tools import plain_tool
from agent_skills_mcp.tools.atlas_build import follow, opened_service, refused

type TrackedKeys = Annotated[
    list[str] | None,
    Field(description="Keys of tracked things, such as codebase:billing. Leave out for all of them."),
]
type Owner = Annotated[
    str | None,
    Field(description="Who is responsible for it: a person, a team or any text. Leave out unless the user says it."),
]


def describe_size(count: FileCount) -> str:
    """Files, lines and rough tokens of the two passes."""
    tokens = count.characters // 4
    return (
        f"read {count.new + count.changed} files, {count.lines} lines: about {tokens} tokens for the extract pass "
        f"(small model) and {tokens} for the review pass (top model)"
    )


def write_estimate_lines(estimates: Sequence[RepoEstimate]) -> list[str]:
    total = FileCount(
        new=sum(estimate.files.new for estimate in estimates),
        changed=sum(estimate.files.changed for estimate in estimates),
        unchanged=sum(estimate.files.unchanged for estimate in estimates),
        lines=sum(estimate.files.lines for estimate in estimates),
        characters=sum(estimate.files.characters for estimate in estimates),
    )
    return [
        *(
            f"{estimate.key}: {estimate.files.new} new, {estimate.files.changed} changed, "
            f"{estimate.files.unchanged} unchanged files; {describe_size(estimate.files)}"
            for estimate in estimates
        ),
        f"total: {describe_size(total)}",
        "Tool results, prompts and planning add to these tokens. The view and routine definitions of a catalog "
        "import are not counted.",
    ]


def describe_read(read: TrackedRead) -> str:
    match read.outcome:
        case SourcesAdded(files=files, not_text=not_text, gone=gone):
            return f"{read.key}: read {files} files, skipped {not_text} that are not text, {gone} gone"
        case CatalogImported(claims=claims, definitions=definitions, gone=gone):
            return f"{read.key}: imported {claims} new claims and {definitions} definitions, {gone} definitions gone"
        case MissingRowsFile(path=path):
            return f"{read.key}: no rows file at {path}; export the catalog there to import it"
        case Refused(problems=problems):
            return f"{read.key}: refused: {'; '.join(problems)}"
        case _:
            assert_never(read.outcome)


def describe_tracked(item: TrackedItem) -> str:
    match item:
        case TrackedItem(root=None, catalog_path=None):
            return item.key
        case TrackedItem(root=None, catalog_path=rows_file):
            return f"{item.key} rows file {rows_file}"
        case TrackedItem(root=root):
            return f"{item.key} {root}"


def describe_owner(item: TrackedItem) -> str:
    match item.owner:
        case None:
            return ""
        case owner:
            return f", owner {owner}"


def select_items(service: AtlasService, keys: list[str] | None, limit: int) -> list[TrackedItem] | ToolResult:
    match service.select_tracked(keys):
        case Refused(problems=problems):
            return refused(problems, limit)
        case list() as items:
            return items


@plain_tool
def atlas_track_repo(
    project: ProjectId,
    path: Annotated[AbsolutePath, Field(description="Absolute path of the repository's directory.")],
    name: Annotated[str | None, Field(description="The codebase name. Leave out to use the directory name.")] = None,
    patterns: Annotated[
        list[GlobPattern] | None,
        Field(description="Glob patterns relative to the directory. Leave out for the default ones."),
    ] = None,
    owner: Owner = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Track a repository: declare it as a codebase and record its directory and file patterns. Reads no file and
    starts no build. Again for a tracked repository: updates its directory and patterns, and its owner when given.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.track_repo(path, name, patterns, owner, datetime.now(UTC))
    follow(index, service)
    match result:
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case codebase:
            which = "the default patterns" if patterns is None else f"{len(patterns)} patterns"
            return ToolResult(content=f"Tracked {key_of(codebase)} at {path} with {which}. Nothing was read.")


@plain_tool
def atlas_track_source(
    project: ProjectId,
    name: Annotated[str, Field(description="The source name, such as warehouse.")],
    catalog_path: Annotated[
        AbsolutePath | None,
        Field(description="Absolute path of a catalog rows file to import at build time, if there is one."),
    ] = None,
    owner: Owner = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Track a data source: declare it as a system and record the rows file of its catalog, if any. Reads no file
    and starts no build.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.track_source(name, catalog_path, owner, datetime.now(UTC))
    follow(index, service)
    match result:
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case system:
            rows = "" if catalog_path is None else f", with the rows file {catalog_path} to import at build time"
            return ToolResult(content=f"Tracked {key_of(system)}{rows}. Nothing was read.")


@plain_tool
def atlas_tracked(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    List what the atlas tracks, from the database alone: each repository and source with its path, state
    (tracked: nothing read yet, building: open tasks, built) and owner if any, the declared concepts with their
    definitions, and the claim counts by state.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            listed = service.list_tracked()
        case _ as unreachable:
            assert_never(unreachable)
    return ToolResult(
        content="\n".join(
            (
                *(f"{describe_tracked(thing.item)} {thing.state}{describe_owner(thing.item)}" for thing in listed.things),
                *(() if listed.things else ("Nothing is tracked.",)),
                *(f"{concept}: {definition}" for concept, definition in listed.concepts),
                *(() if listed.concepts else ("No concept is declared.",)),
                "claims: " + ", ".join(f"{state} {listed.claims[state]}" for state in State),
            )
        )
    )


@plain_tool
def atlas_untrack(
    project: ProjectId,
    key: Annotated[str, Field(description="The key of a tracked thing, such as codebase:billing.")],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """Stop tracking a repository or source. Its claims, documents and tasks stay."""
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    if not service.untrack(key, datetime.now(UTC)):
        return ToolResult(content=f"{key} is not tracked.", is_error=True)
    return ToolResult(content=f"Untracked {key}. Its claims, documents and tasks stay.")


@plain_tool
def atlas_estimate(
    project: ProjectId,
    keys: TrackedKeys = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Estimate a build without a model: for each tracked repository, the new, changed and unchanged files against
    what the atlas holds, and the files, lines and rough tokens that the extract and review passes read. Writes
    nothing.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match select_items(service, keys, settings.atlas.listed_problems):
        case ToolResult() as refusal:
            return refusal
        case items:
            pass
    return ToolResult(content="\n".join(write_estimate_lines(service.estimate(items))))


@plain_tool
def atlas_read_tracked(
    project: ProjectId,
    keys: TrackedKeys = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    The first step of a build: read the files of each tracked repository, as atlas_add_sources does, and import
    the rows file of each tracked source that has one, as atlas_import_catalog does. Returns counts per item.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match select_items(service, keys, settings.atlas.listed_problems):
        case ToolResult() as refusal:
            return refusal
        case items:
            pass
    try:
        done = service.read_tracked(items, datetime.now(UTC))
    except OSError as error:
        return ToolResult(content=f"Could not read the sources: {error}", is_error=True)
    finally:
        follow(index, service)
    return ToolResult(content="\n".join((*(describe_read(read) for read in done), "Call atlas_map, then atlas_plan.")))


@plain_tool
def atlas_concept_candidates(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Only when the person asks to find concepts. Lists glossary-like files of the tracked repositories and of the
    documents the atlas holds, and the most common words of declared field names with their counts. Writes
    nothing.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            found = service.find_concept_candidates(settings.atlas.listed_words)
        case _ as unreachable:
            assert_never(unreachable)
    words = ", ".join(f"{word} {count}" for word, count in found.words)
    return ToolResult(
        content="\n".join(
            (
                *(("glossary-like files:", *found.files) if found.files else ("No glossary-like file.",)),
                f"field name words: {words}" if words else "No declared field.",
            )
        )
    )


ATLAS_TRACK_TOOLS: list[Tool] = [
    atlas_track_repo,
    atlas_track_source,
    atlas_tracked,
    atlas_untrack,
    atlas_estimate,
    atlas_read_tracked,
    atlas_concept_candidates,
]
