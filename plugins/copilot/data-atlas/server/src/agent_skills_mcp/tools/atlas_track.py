from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from math import floor
from pathlib import Path, PurePosixPath
from typing import Annotated, assert_never

from fastmcp.tools import Tool, ToolResult
from pydantic import BaseModel, BeforeValidator, Field, PositiveInt, StringConstraints, TypeAdapter, ValidationError
from sqlalchemy import Engine

from agent_skills_mcp.atlas.boundary import Refused
from agent_skills_mcp.atlas.claims import State
from agent_skills_mcp.atlas.coverage import (
    CoverageStatus,
    CoveredPart,
    PartFailed,
    PartRead,
    PartSkipped,
    SourceCoverage,
    status_of,
)
from agent_skills_mcp.atlas.refs import CodebaseRef, PersonRef, SystemRef, key_of
from agent_skills_mcp.atlas.render import counted
from agent_skills_mcp.atlas.search import ThingIndex
from agent_skills_mcp.atlas.service import (
    AtlasService,
    CatalogImported,
    ConnectionMap,
    FileText,
    GivenSpeaker,
    ItemOutcome,
    MissingDocuments,
    MissingRowsFile,
    NoPatterns,
    NoRowsFile,
    PartText,
    ReadAtRegistration,
    RepoFiles,
    RepoSummaries,
    SourceEstimate,
    SourcesAdded,
    StoredTranscript,
    SummariesRecorded,
    TrackedRead,
    TranscriptRegistered,
    Untracked,
    WholeText,
)
from agent_skills_mcp.atlas.sources import SourceKind, SourceKindName
from agent_skills_mcp.atlas.statements import AuthorityLevel
from agent_skills_mcp.atlas.store import inside_source_text
from agent_skills_mcp.atlas.tracking import FileCount, MappedConnection, TrackedItem, join_names
from agent_skills_mcp.deps import GetServerSettingsDep, GetStorePathDep, GetThingIndexDep, GetWriterDep
from agent_skills_mcp.models.atlas import ProjectId, RepoFile, ThingKey
from agent_skills_mcp.models.base import AbsolutePath
from agent_skills_mcp.settings import ResultLimit, ResultUnit, ServerSettings
from agent_skills_mcp.text_tools import LenientTool, plain_tool
from agent_skills_mcp.tools.atlas_build import follow, opened_service, refused

type RepoKey = Annotated[CodebaseRef, Field(description="The key of a tracked repository, such as codebase:billing.")]
type TrackedKeys = Annotated[
    list[ThingKey] | None,
    Field(description="Keys of tracked things, such as codebase:billing. Leave out for all of them."),
]
type Listed = Annotated[PositiveInt, Field(description="The most file paths to list.")]
type Owner = Annotated[
    str | None,
    Field(description="Who is responsible for it: a person, a team or any text. Leave out unless the user says it."),
]


def describe_no_patterns(key: str) -> str:
    return (
        f"{key}: its files are not chosen, so nothing of it is read. List them with atlas_repo_files and "
        "set them with atlas_track_repo."
    )


def files_to_read(files: FileCount | NoPatterns | MissingDocuments | StoredTranscript) -> int:
    """The new and changed files, the stored transcripts that wait to be extracted, else none."""
    match files:
        case FileCount(new=new, changed=changed):
            return new + changed
        case StoredTranscript(waiting=waiting):
            return waiting
        case NoPatterns() | MissingDocuments():
            return 0
        case _:
            assert_never(files)


def describe_estimate(estimate: SourceEstimate) -> str:
    match estimate.files:
        case FileCount(new=new, changed=changed, unchanged=unchanged):
            return (
                f"{estimate.key}: {counted(new, 'new file')}, {counted(changed, 'changed file')}, "
                f"{counted(unchanged, 'unchanged file')}"
            )
        case NoPatterns():
            return describe_no_patterns(estimate.key)
        case MissingDocuments(path=path):
            return f"{estimate.key}: nothing at {path}; track it again with its path, or untrack it"
        case StoredTranscript(waiting=waiting):
            return (
                f"{estimate.key}: stored at registration, {counted(waiting, 'document waits', 'documents wait')} "
                "to be extracted; register it again to read a changed file"
            )
        case _:
            assert_never(estimate.files)


def write_estimate_lines(estimates: Sequence[SourceEstimate]) -> list[str]:
    to_read = sum(files_to_read(estimate.files) for estimate in estimates)
    return [*(describe_estimate(estimate) for estimate in estimates), f"total: {counted(to_read, 'file')} to read"]


def describe_outcome(key: str, outcome: ItemOutcome) -> str:
    match outcome:
        case SourcesAdded(files=files, not_text=not_text, unreadable=unreadable, gone=gone):
            failed = f", {unreadable} that could not be read" if unreadable else ""
            return f"{key}: read {files} files, skipped {not_text} that are not text{failed}, {gone} gone"
        case CatalogImported(claims=claims, definitions=definitions, gone=gone):
            return f"{key}: imported {claims} new claims and {definitions} definitions, {gone} definitions gone"
        case MissingRowsFile(path=path):
            return f"{key}: no rows file at {path}; export the catalog there to import it"
        case MissingDocuments(path=path):
            return f"{key}: nothing at {path}; track it again with its path, or untrack it"
        case ReadAtRegistration():
            return f"{key}: read when it was registered; register it again to read a changed file"
        case NoPatterns():
            return describe_no_patterns(key)
        case NoRowsFile():
            return f"{key}: no rows file to import"
        case Refused(problems=problems):
            return f"{key}: refused: {'; '.join(problems)}"
        case _:
            assert_never(outcome)


def describe_read(read: TrackedRead) -> str:
    again = f"; {read.again} documents read again by a newer reader" if read.again else ""
    return f"{describe_outcome(read.key, read.outcome)}{again}"


def describe_tracked(item: TrackedItem) -> str:
    match item:
        case TrackedItem(path=Path() as path):
            return f"{item.key} {item.kind} {path}"
        case TrackedItem(root=None, catalog_path=None):
            return item.key
        case TrackedItem(root=None, catalog_path=rows_file):
            return f"{item.key} rows file {rows_file}"
        case TrackedItem(root=root):
            return f"{item.key} {root}"


type ScopeNames = Annotated[
    list[Annotated[str, Field(min_length=1)]],
    Field(
        description="The names that start the path of each dataset it holds, outermost first, as the system spells "
        "them. As many levels as are known."
    ),
]


def scopes_in_their_form(value: object) -> object:
    """
    The scopes of a source as given, when they are a list of parts and each part is a list of names. Another form
    is refused with the form and its examples, not only with the type that it breaks.
    """
    form = (
        'scopes must be a list of parts, each part a list of names, outermost first: [["sales"]] for the schema '
        'sales, [["erp", "sales"]] for the schema sales of the database erp'
    )
    try:
        return TypeAdapter(list[list[object]] | None).validate_python(value)
    except ValidationError as error:
        raise ValueError(form) from error


class ConnectionMapping(BaseModel):
    """How code names one connection, and what that connection reaches."""

    system: SystemRef
    identifier: Annotated[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] | None,
        Field(
            description="The name that code uses when it opens or picks the connection, spelled as the code that "
            "runs statements spells it: a variable, an attribute, a setting, a profile, a decorator argument. Leave "
            "out, with `repo`, for the system of the repo: the one that a unit naming no connection runs on.",
        ),
    ] = None
    scope: ScopeNames = []
    note: Annotated[
        str | None,
        Field(description="How you resolved it: the file and line that shows it, or the user's words."),
    ] = None


def describe_scopes(item: TrackedItem) -> str:
    return f", scopes {', '.join(item.scopes)}" if item.scopes else ""


def describe_connection(item: MappedConnection) -> str:
    note = "" if item.note is None else f" ({item.note})"
    where = "" if item.codebase is None else f" in {item.codebase}"
    named = f"connection {item.identifier}" if item.identifier else "system of a unit that names no connection"
    return f"{named}{where} = {item.reaches}{note}"


def describe_owner(item: TrackedItem) -> str:
    match item.owner:
        case None:
            return ""
        case owner:
            return f", owner {owner}"


def describe_patterns(item: TrackedItem) -> str:
    match item:
        case TrackedItem(root=Path(), patterns=None):
            return ", no files chosen"
        case _:
            return ""


def describe_generated(paths: Sequence[PurePosixPath]) -> list[str]:
    """The generated files that a listing left out, and how to read or list one."""
    if not paths:
        return []
    return [
        "Not listed, as generated (a lockfile, a `linguist-generated` git attribute, or an `@generated` or `DO NOT "
        "EDIT` header). Choose one by name to read it, or set `linguist-generated=false` in .gitattributes to list "
        f"it: {', '.join(path.as_posix() for path in paths)}"
    ]


def describe_repo_files(found: RepoFiles, limit: int) -> list[str]:
    """The chosen files, the files of the repo, at most `limit` of them, and the folders the listing skipped."""
    match found.item.patterns:
        case None:
            chosen = ["No files are chosen: nothing of this repo is read until they are."]
        case tuple() as paths:
            chosen = [f"chosen: {', '.join(paths)}"]
    files = found.listing.files
    unlisted = len(files) - limit
    skipped = found.listing.skipped
    return [
        *chosen,
        *((f"{len(files)} files:", *(path.as_posix() for path in files[:limit])) if files else ("No file listed.",)),
        *((f"{unlisted} more not listed: list one folder at a time.",) if unlisted > 0 else ()),
        *(
            (
                "Not listed, as test, vendored, generated, build, dot or .gitignore folders, or ignored files. List a "
                f"folder with `folder`; its files can be chosen like any other, and an ignored file by name: {', '.join(path.as_posix() for path in skipped)}",
            )
            if skipped
            else ()
        ),
        *describe_generated(found.listing.generated),
    ]


def describe_text(found: FileText) -> list[str]:
    match found.content:
        case WholeText(text=text):
            return [f"== {found.path}", *text.splitlines()]
        case PartText(text=text, lines=lines, total_lines=total):
            return [
                f"== {found.path}: lines 1 to {lines} of {total}; the whole file is larger than one batch",
                *text.splitlines(),
            ]
        case _ as unreachable:
            assert_never(unreachable)


def describe_summaries(found: RepoSummaries) -> list[str]:
    """
    The counts, the stored summaries that match their file, then each batch to summarize by its first and last
    file, then the files that are not text and the folders the listing skipped, one per line.
    """
    tokens = sum(batch.tokens for batch in found.unsummarized)
    files = sum(len(batch.files) for batch in found.unsummarized)
    return [
        f"{len(found.summarized)} files with a summary, {files} to summarize in {len(found.unsummarized)} batches "
        f"of about {tokens} tokens in all, {len(found.not_text)} not text.",
        *(f"{path}: {summary}" for path, summary in found.summarized),
        *(("to summarize, each batch by its first and last file:",) if found.unsummarized else ()),
        *(
            f"batch {number}, {len(batch.files)} files, about {batch.tokens} tokens: "
            f"first {batch.files[0]} last {batch.files[-1]}"
            for number, batch in enumerate(found.unsummarized, start=1)
        ),
        *(("not text:",) if found.not_text else ()),
        *found.not_text,
        *(
            ("not listed, as test, vendored, generated, build, dot or .gitignore folders, or ignored files:",)
            if found.skipped
            else ()
        ),
        *map(str, found.skipped),
        *describe_generated(found.generated),
    ]


type Measure = Callable[[str], int]


def utf8_length(text: str) -> int:
    return len(text.encode())


def page_measures(limits: Sequence[ResultLimit], bytes_per_token: float) -> list[tuple[int, Measure]]:
    """
    Each limit as a budget and the measure of text it counts. The server cannot count tokens, so a token limit
    becomes UTF-8 bytes at `bytes_per_token`, the tokenizer's low end, which overestimates the tokens.
    """

    def measure(limit: ResultLimit) -> tuple[int, Measure]:
        match limit.unit:
            case ResultUnit.characters:
                return limit.value(), len
            case ResultUnit.bytes:
                return limit.value(), utf8_length
            case ResultUnit.tokens:
                return floor(limit.value() * bytes_per_token), utf8_length

    return [measure(limit) for limit in limits]


def cut_to_fit(line: str, room: Sequence[tuple[int, Measure]]) -> str:
    """The line, or its longest start that fits every budget with a closing `…`."""
    if all(measure(line) <= budget for budget, measure in room):
        return line
    low, high = 0, len(line)
    while low < high:
        middle = (low + high + 1) // 2
        if all(measure(f"{line[:middle]}…") <= budget for budget, measure in room):
            low = middle
        else:
            high = middle - 1
    return f"{line[:low]}…"


def page_of(lines: Sequence[str], number: int, measures: Sequence[tuple[int, Measure]]) -> str | Refused:
    """
    Page `number` of the lines, each page with its closing line within every budget of `measures`. A line longer
    than a page is cut to fit it. Every page but the last ends with a line that names the next page.
    """
    closing = "page {} of {}: call again with `page: {}` for the rest."
    longest = closing.format(len(lines), len(lines), len(lines))
    room = [(budget - measure(longest) - measure("\n"), measure) for budget, measure in measures]
    pages: list[list[str]] = [[]]
    used = [0 for _ in room]
    for line in (cut_to_fit(line, room) for line in lines):
        sizes = [measure(f"{line}\n") for _, measure in room]
        if pages[-1] and any(spent + size > budget for spent, size, (budget, _) in zip(used, sizes, room, strict=True)):
            pages.append([])
            used = [0 for _ in room]
        pages[-1].append(line)
        used = [spent + size for spent, size in zip(used, sizes, strict=True)]
    if number > len(pages):
        return Refused((f"page {number} does not exist: there are {len(pages)} pages",))
    more = (closing.format(number, len(pages), number + 1),) if number < len(pages) else ()
    return "\n".join((*pages[number - 1], *more))


def select_items(service: AtlasService, keys: list[str] | None, limit: int) -> list[TrackedItem] | ToolResult:
    match service.select_tracked(keys):
        case Refused(problems=problems):
            return refused(problems, limit)
        case list() as items:
            return items


def holding_store_refusal(source: Path, store: Path) -> ToolResult | None:
    """The refusal of a source to track whose directory or file is or holds the store. None: it does not hold it."""
    if not store.resolve().is_relative_to(source.resolve()):
        return None
    return ToolResult(content=inside_source_text(store, f"at {source}, which this call would track"), is_error=True)


@plain_tool
def atlas_track_repo(
    project: ProjectId,
    path: Annotated[AbsolutePath, Field(description="Absolute path of the repository's directory.")],
    name: Annotated[str | None, Field(description="The codebase name. Leave out to use the directory name.")] = None,
    files: Annotated[
        list[RepoFile] | None,
        Field(
            description="The files to read, each named by its path relative to the directory. No wildcard. Leave "
            "out to keep the files it has."
        ),
    ] = None,
    owner: Owner = None,
    listed: Listed = 500,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    Track a repository: declare it as a codebase and record its directory and the files to read. Reads no file
    content and starts no build. Again for a tracked repository: updates its directory, and its files and owner
    when given. Without files, returns the file paths of the repo to choose them from. Refuses a directory that
    holds the atlas store.
    """
    if (refusal := holding_store_refusal(path, store)) is not None:
        return refusal
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.track_repo(path, name, files, owner, datetime.now(UTC))
    follow(index, service)
    match result:
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case codebase:
            pass
    match service.select_tracked([key_of(codebase)]):
        case [TrackedItem(patterns=tuple() as chosen)]:
            return ToolResult(
                content=f"Tracked {key_of(codebase)} at {path} with {len(chosen)} files. Nothing was read."
            )
        case _:
            pass
    match service.list_repo_files(key_of(codebase), None):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case RepoFiles() as found:
            return ToolResult(
                content="\n".join(
                    (f"Tracked {key_of(codebase)} at {path}. Nothing was read.", *describe_repo_files(found, listed))
                )
            )
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_repo_files(
    project: ProjectId,
    key: RepoKey,
    folder: Annotated[
        RepoFile | None, Field(description="A folder relative to the directory. Leave out for the whole repo.")
    ] = None,
    listed: Listed = 500,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    The file paths of a tracked repository, to choose the files to read, and its chosen files if set. Names the
    test, vendored, generated, build and dot folders it does not enter; pass one as `folder` to list it. Reads no
    file content.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    below = None if folder is None else PurePosixPath(folder)
    match service.list_repo_files(key_of(key), below):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case RepoFiles() as found:
            return ToolResult(
                content="\n".join((f"{key_of(key)} {found.item.root}", *describe_repo_files(found, listed)))
            )
        case _ as unreachable:
            assert_never(unreachable)


type BatchTokens = Annotated[
    PositiveInt,
    Field(description="The most estimated tokens of file text in one summary batch, as the skill gives it."),
]


type Page = Annotated[
    PositiveInt, Field(description="The page to give. A result that has more ends with the next page's number.")
]
type FirstFile = Annotated[
    RepoFile, Field(description="The first file of one batch, as atlas_file_summaries names it.")
]
type LastFile = Annotated[RepoFile, Field(description="The last file of that batch, as atlas_file_summaries names it.")]
type SummaryFolder = Annotated[
    RepoFile | None,
    Field(description="A folder relative to the directory. Leave out for the whole repo."),
]


@plain_tool
def atlas_file_texts(
    project: ProjectId,
    key: RepoKey,
    first: FirstFile,
    last: LastFile,
    folder: Annotated[
        RepoFile | None,
        Field(description="The folder passed to the atlas_file_summaries call that named the batch, if any."),
    ] = None,
    page: Page = 1,
    *,
    batch_tokens: BatchTokens,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    The whole text of the files of one batch of atlas_file_summaries, each after a line `== <path>`, to summarize
    what each file does. A file larger than one batch gives only its first lines, and its `==` line says so. One
    page fits one tool result: a page may stop inside a file, and the next page goes on with its lines. Writes
    nothing.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    below = None if folder is None else PurePosixPath(folder)
    match service.file_texts(key_of(key), below, first, last, batch_tokens):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case list() as texts:
            lines = [line for found in texts for line in describe_text(found)] or [
                "Every file of the batch has a summary."
            ]
            return paged(lines, page, settings)
        case _ as unreachable:
            assert_never(unreachable)


def paged(lines: Sequence[str], page: int, settings: ServerSettings) -> ToolResult:
    match page_of(lines, page, page_measures(settings.result_limits, settings.atlas.bytes_per_token)):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case str() as content:
            return ToolResult(content=content)
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_file_summaries(
    project: ProjectId,
    key: RepoKey,
    folder: SummaryFolder = None,
    page: Page = 1,
    *,
    batch_tokens: BatchTokens,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    The stored summaries of the files of a tracked repository, from this or an earlier session, each as
    `<path>: <summary>`. Then, after `to summarize`, the files without a summary or changed since it was written,
    packed into batches of at most `batch_tokens` estimated tokens, each named by its first and last file: one
    summarizer for each batch. One page fits one tool result: read every page. Writes nothing.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    below = None if folder is None else PurePosixPath(folder)
    match service.file_summaries(key_of(key), below, batch_tokens):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case RepoSummaries() as found:
            return paged(describe_summaries(found), page, settings)
        case _ as unreachable:
            assert_never(unreachable)


@LenientTool.from_function
def atlas_record_summaries(
    project: ProjectId,
    key: RepoKey,
    summaries: Annotated[
        dict[RepoFile, Annotated[str, Field(min_length=1)]],
        Field(min_length=1, description="Each file's path, as atlas_file_texts gave it, and its summary."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Store a summary of each file, so that a later session reuses it until the file changes. A file that
    is missing or not text is not stored.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match service.record_summaries(key_of(key), summaries, datetime.now(UTC)):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case SummariesRecorded(recorded=recorded, not_read=()):
            return ToolResult(content=f"Stored {recorded} summaries.")
        case SummariesRecorded(recorded=recorded, not_read=not_read):
            return ToolResult(
                content=f"Stored {recorded} summaries. Not stored, missing or not text: {', '.join(not_read)}"
            )
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_track_source(
    project: ProjectId,
    name: Annotated[str, Field(description="The source name, such as warehouse.")],
    catalog_path: Annotated[
        AbsolutePath | None,
        Field(description="Absolute path of a catalog rows file to import at build time, if there is one."),
    ] = None,
    owner: Owner = None,
    scopes: Annotated[
        list[ScopeNames] | None,
        BeforeValidator(scopes_in_their_form),
        Field(
            description="The parts of the source in use, when the user or the code names them: a list of parts, each "
            'part a list of names, outermost first, such as [["sales"]] for the schema sales, or [["erp", "sales"]] '
            "for the schema sales of the database erp. Leave out to keep the scopes it has; an empty list clears them."
        ),
    ] = None,
    part_of: Annotated[
        str | None,
        Field(
            description="The name of a tracked source that holds this one, such as the server or platform of a "
            "database. Lookups on that source then include this one."
        ),
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Track a data source: declare it as a system and record the rows file of its catalog, if any, and the parts of
    it in use, if known. Reads no file and starts no build. Again for a tracked source: updates what is given.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.track_source(name, catalog_path, owner, datetime.now(UTC), scopes, part_of)
    follow(index, service)
    match result:
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case system:
            rows = "" if catalog_path is None else f", with the rows file {catalog_path} to import at build time"
            parts = "" if not scopes else f", scopes {', '.join(sorted(join_names(names) for names in scopes))}"
            return ToolResult(content=f"Tracked {key_of(system)}{rows}{parts}. Nothing was read.")


@plain_tool
def atlas_track_documents(
    project: ProjectId,
    path: Annotated[
        AbsolutePath, Field(description="Absolute path of a file or a folder of written text outside every repo.")
    ],
    name: Annotated[str | None, Field(description="The source name. Leave out to use the file or folder name.")] = None,
    kind: Annotated[
        SourceKindName,
        Field(
            description="The kind of the source. Leave out for written text. catalog, transcript and rendering have "
            "their own tools. Another kind, such as wiki, is written in plain words. The source orders do not name it, so "
            "it comes after each kind that they name, equal with every other such kind.",
        ),
    ] = SourceKind.document,
    owner: Owner = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    Track a file or a folder of written text, such as notes or a wiki export, that no tracked repository holds,
    as a document source. A build reads each text file of it, outside test, vendored, generated, build, dot and
    ignored folders, as documents with line numbers. Reads no file now and starts no build. Again for a tracked
    source: updates its path, kind and owner. Refuses a folder that holds the atlas store.
    """
    if (refusal := holding_store_refusal(path, store)) is not None:
        return refusal
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match service.track_documents(path, name, kind, owner, datetime.now(UTC)):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case str() as key:
            return ToolResult(content=f"Tracked {key} of the kind {kind} at {path}. Nothing was read.")
        case _ as unreachable:
            assert_never(unreachable)


class SpeakerGiven(BaseModel):
    """What the user says of one speaker label. Each part is optional."""

    person: PersonRef | None = Field(
        default=None,
        description="The person the label names, such as person:ann-lee. Give one key to two labels, or to the "
        "labels of two transcripts, that name one person. Leave out to make the key from the label.",
    )
    role: Annotated[str, Field(min_length=1)] | None = Field(
        default=None, description="The person's role, such as a job title, as the user gives it."
    )
    authority: AuthorityLevel | None = Field(
        default=None,
        description="How far the person's words decide a question, as the user says: authoritative or informed. "
        "Only the user's words: never infer it.",
    )


def registered_lines(registered: TranscriptRegistered) -> list[str]:
    """The transcript and its revision, each given label with its person, and what the store did not record."""
    return [
        f"Tracked {registered.key} and stored {registered.document}@{registered.revision}.",
        *(
            [
                "Listed labels, each with its person:",
                *(f"  {person.label}: {person.person}" for person in registered.given),
            ]
            if registered.given
            else []
        ),
        *(
            [
                "Listed labels without a person:",
                *(f"  {speaker.label}: {speaker.person}, {speaker.reason}" for speaker in registered.without_person),
            ]
            if registered.without_person
            else []
        ),
        *(
            ["Statements of the user not recorded:", *(f"  {problem}" for problem in registered.unrecorded)]
            if registered.unrecorded
            else []
        ),
    ]


@plain_tool
def atlas_track_transcript(
    project: ProjectId,
    path: Annotated[
        AbsolutePath,
        Field(
            description="Absolute path of the transcript, a UTF-8 text file, or of a folder: each UTF-8 text file "
            "below it is one transcript."
        ),
    ],
    name: Annotated[
        str | None,
        Field(
            description="The transcript name. Leave out to use the file name without its suffix. A transcript of a "
            "folder takes its path below the folder without its suffix."
        ),
    ] = None,
    speakers: Annotated[
        dict[Annotated[str, Field(pattern=r"\S")], SpeakerGiven] | None,
        Field(
            description="By speaker label that the user speaks of, as the transcript writes it: the person it "
            "names, the role and the authority that the user gives. The extractor names the speaker of each quote."
        ),
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    Track a transcript and store its text now, as written. Its lines wait to be extracted like any document; the
    extractor names the speaker of each quote. Records the person, role and authority that the user gives for
    each listed label. Again for a tracked transcript: reads the file again. A folder: tracks each UTF-8 text file
    below it as one transcript, and lists each file left out with the reason. Refuses the file of the atlas store.
    """
    if (refusal := holding_store_refusal(path, store)) is not None:
        return refusal
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    given = {
        label: GivenSpeaker(speaker.person, speaker.role, speaker.authority)
        for label, speaker in (speakers or {}).items()
    }
    if path.is_dir():
        found = service.track_transcripts(path, given, datetime.now(UTC))
        follow(index, service)
        lines = [
            f"Tracked {counted(len(found.registered), 'transcript')} below {path}. Call atlas_map, then atlas_plan, "
            "to extract them.",
            *(line for registered in found.registered for line in registered_lines(registered)),
            *(
                [
                    f"Left out {counted(len(found.left_out), 'file')}:",
                    *(f"  {left.path}: {left.reason}" for left in found.left_out),
                ]
                if found.left_out
                else []
            ),
        ]
        return ToolResult(content="\n".join(lines))
    result = service.track_transcript(path, name, given, datetime.now(UTC))
    follow(index, service)
    match result:
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case TranscriptRegistered() as registered:
            lines = registered_lines(registered)
            lines[0] += " Call atlas_map, then atlas_plan, to extract it."
            return ToolResult(content="\n".join(lines))
        case _ as unreachable:
            assert_never(unreachable)


def coverage_line(covered: CoveredPart) -> str:
    match covered:
        case PartRead(part=part):
            return f"  read {part}"
        case PartSkipped(part=part, reason=reason):
            return f"  skipped {part} ({reason})"
        case PartFailed(part=part, reason=reason):
            return f"  failed {part} ({reason})"
        case _:
            assert_never(covered)


def coverage_lines(found: Sequence[SourceCoverage]) -> list[str]:
    """The counts by status, then each source with its parts by status: read, skipped, failed."""
    by_status = {
        source.source: {
            status: [covered for covered in source.parts if status_of(covered)[0] is status]
            for status in CoverageStatus
        }
        for source in found
    }
    counts = Counter({status: sum(len(parts[status]) for parts in by_status.values()) for status in CoverageStatus})
    return [
        ", ".join(f"{status} {counts[status]}" for status in CoverageStatus),
        *(
            line
            for source, parts in by_status.items()
            for line in (
                f"{source}:",
                *(coverage_line(covered) for status in CoverageStatus for covered in parts[status]),
            )
        ),
    ]


@plain_tool
def atlas_coverage(
    project: ProjectId,
    keys: TrackedKeys = None,
    page: Page = 1,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    What the latest read of each tracked source covered: first the counts of parts read, skipped and failed, then
    each source with its parts, read first, then skipped and failed, each with its reason. A part is a file, or a
    folder that the read did not enter. One page fits one tool result: read every page. Writes nothing.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    found = service.coverage(keys)
    if not found:
        return ToolResult(content="No source was read yet. A build reads them with atlas_read_tracked.")
    return paged(coverage_lines(found), page, settings)


@plain_tool
def atlas_map_connections(
    project: ProjectId,
    connections: Annotated[
        list[ConnectionMapping] | None,
        Field(description="Connections to add, or to replace by identifier. Leave out to list them."),
    ] = None,
    forget: Annotated[list[str] | None, Field(description="Identifiers to forget.")] = None,
    *,
    forget_repo_system: Annotated[
        bool,
        Field(
            description="Forget the system of the repo given in `repo`, which a connection without an identifier set."
        ),
    ] = False,
    repo: Annotated[
        CodebaseRef | None,
        Field(
            description="The key of the tracked repo whose code uses these identifiers, such as codebase:etl. This "
            "call adds, replaces and forgets only that repo's connections. Leave out when every tracked repo means "
            "the same thing by each identifier."
        ),
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Record which system each connection in code reaches, so that every extract and review task attributes a
    statement to the system it runs on. Code often picks the system only by the connection it uses, and defines
    that connection in another file. Each system must be tracked first. Two repos can use one identifier for
    different systems: a connection mapped with `repo` holds for that repo's files only, and there it replaces
    the connection of the same identifier that was mapped without `repo`. A connection without an identifier, with
    `repo`, is the system of the repo: a unit of the repo that names no connection, such as a SQL file, runs its
    statements on it, and changing it reopens the extracted units of the repo that hold a statement that rests on it or a gap of an unknown connection that names none. A unit that was extracted before, and
    that names a connection whose system or scope this call adds, changes or forgets for the unit's repo, waits to
    be extracted again; no other unit does. Returns every mapped connection and the count of such units. Reads no
    file and starts no build.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    mapped = [
        MappedConnection(
            identifier="" if item.identifier is None else item.identifier,
            system=key_of(item.system),
            scope=join_names(item.scope) or None,
            note=(item.note or "").strip() or None,
        )
        for item in connections or ()
    ]
    forgetting = [*(forget or ()), *(("",) if forget_repo_system else ())]
    outcome = service.map_connections(None if repo is None else key_of(repo), mapped, forgetting, datetime.now(UTC))
    follow(index, service)
    match outcome:
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case ConnectionMap(connections=listed, forgotten=forgotten, units=units, lines=lines):
            return ToolResult(
                content="\n".join(
                    (
                        *((f"Forgot {forgotten} connections.",) if forget or forget_repo_system else ()),
                        *(describe_connection(item) for item in listed),
                        *(() if listed else ("No connection is mapped.",)),
                        *(
                            (
                                f"{units} extracted units ({lines} lines) name a connection that changed and wait "
                                "to be extracted again. Run the build.",
                            )
                            if units
                            else ()
                        ),
                    )
                )
            )
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_tracked(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    List what the atlas tracks, from the database alone: each repository and source with its path, state
    (tracked: nothing read yet, waiting: read, with lines that wait to be extracted, building: open tasks,
    built: each read line extracted, no rows file: a system whose facts only the sources that name it state) and owner if any, the declared concepts with their
    definitions, and the claim counts by state. A source shows the parts of it in use, if set. Then each mapped
    connection: an identifier in code, the repo that uses it unless every repo does, and the start of the key of
    each dataset it reaches.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            listed = service.list_tracked()
            connections = service.list_connections()
        case _ as unreachable:
            assert_never(unreachable)
    return ToolResult(
        content="\n".join(
            (
                *(
                    f"{describe_tracked(thing.item)} {thing.state}{describe_patterns(thing.item)}"
                    f"{describe_scopes(thing.item)}{describe_owner(thing.item)}"
                    for thing in listed.things
                ),
                *(() if listed.things else ("Nothing is tracked.",)),
                *(describe_connection(item) for item in connections),
                *(
                    f"{concept}: {'definition not known' if definition is None else definition}"
                    for concept, definition in listed.concepts
                ),
                *(() if listed.concepts else ("No concept is declared.",)),
                "claims: " + ", ".join(f"{state} {listed.claims[state]}" for state in State),
            )
        )
    )


@plain_tool
def atlas_untrack(
    project: ProjectId,
    key: Annotated[ThingKey, Field(description="The key of a tracked thing, such as codebase:billing.")],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Stop tracking a repository or source. Its claims, documents and done tasks stay. Once no project tracks it,
    its open and failed tasks are deleted, so tracking it again plans their lines again.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match service.untrack(key, datetime.now(UTC)):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case Untracked(deleted_tasks=deleted):
            follow(index, service)
            return ToolResult(
                content=f"Untracked {key}. Its claims, documents and done tasks stay. Deleted {deleted} open or "
                "failed tasks."
            )
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_estimate(
    project: ProjectId,
    keys: TrackedKeys = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Estimate a build without a model: for each tracked repository and document source, the new, changed and
    unchanged files against what the atlas holds; for each transcript, its stored transcripts that wait to be
    extracted; and the number of files that a build reads. A repository without chosen files is named and not
    read. Writes nothing.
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
    the rows file of each tracked source that has one, as atlas_import_catalog does. Returns counts per item. A
    repository without chosen files is named and not read.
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
    atlas_repo_files,
    atlas_file_texts,
    atlas_file_summaries,
    atlas_record_summaries,
    atlas_track_source,
    atlas_track_documents,
    atlas_track_transcript,
    atlas_coverage,
    atlas_map_connections,
    atlas_tracked,
    atlas_untrack,
    atlas_estimate,
    atlas_read_tracked,
    atlas_concept_candidates,
]
