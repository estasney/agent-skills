import hashlib
import re
import subprocess
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path, PurePosixPath

from pathspec import GitIgnoreSpec
from pydantic import AwareDatetime
from sqlalchemy import Connection, delete, func, select, update
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import BareName, parse_bare_name
from agent_skills_mcp.atlas.coverage import Survey
from agent_skills_mcp.atlas.queries.writes import utc_text
from agent_skills_mcp.atlas.refs import escaped_name
from agent_skills_mcp.models.base import parse_slug


@dataclass(frozen=True)
class TrackedItem:
    key: str
    kind: str
    """The kind of the source."""
    root: Path | None
    catalog_path: Path | None
    patterns: tuple[str, ...] | None
    owner: str | None
    scopes: tuple[str, ...] = ()
    """The parts of a system in use, each the first names of its dataset paths joined by `/`. Empty: all of it."""
    path: Path | None = None
    """The file or folder of a document source, or the file of a transcript."""


@dataclass(frozen=True)
class SourcePath:
    """Where a tracked source is on disk."""

    key: str
    path: Path
    """The directory of a repo, or the file or folder of a document source or a transcript, as tracked."""


@dataclass(frozen=True)
class MappedConnection:
    """An identifier that code uses for a connection, and what it reaches."""

    identifier: str
    """Empty: the system of the repo, which a unit of the repo that names no connection runs its statements on."""
    system: str
    """system:<name>."""
    scope: str | None
    """The first names of the paths of the datasets it reaches, joined by `/`. None: not known."""
    note: str | None
    codebase: str | None = None
    """codebase:<name>, the repo whose code uses the identifier. None: every repo of the project."""

    @property
    def reaches(self) -> str:
        """The start of the key of each dataset it reaches."""
        start = f"dataset:{self.system.removeprefix('system:')}/"
        return start if self.scope is None else f"{start}{self.scope}/"


@dataclass(frozen=True)
class FileCount:
    """Files of a tracked repo against the revisions the atlas holds."""

    new: int
    changed: int
    unchanged: int


def list_excluded_directories() -> frozenset[str]:
    """Never read below these names. Dot directories too."""
    return frozenset(
        {
            "test",
            "tests",
            "__tests__",
            "testdata",
            "fixtures",
            "vendor",
            "vendored",
            "third_party",
            "generated",
            "node_modules",
            "venv",
            "site-packages",
            "__pycache__",
            "build",
            "dist",
            "target",
        }
    )


def name_directory(path: Path) -> BareName:
    """The directory name as a bare name."""
    return parse_bare_name(parse_slug(path.name))


def is_glossary_like(name: str) -> bool:
    return re.search(r"glossary|dictionary|definitions|terms", name.casefold()) is not None


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Glob as a regex on a relative POSIX path. `**` spans directories, `*` and `?` stay in one name."""

    def translate_name(name: str) -> str:
        return "".join({"*": "[^/]*", "?": "[^/]"}.get(char, re.escape(char)) for char in name)

    names = pattern.split("/")
    parts = [
        ("(?:.*/)?" if position < len(names) - 1 else ".*")
        if name == "**"
        else translate_name(name) + ("/" if position < len(names) - 1 else "")
        for position, name in enumerate(names)
    ]
    return re.compile("".join(parts))


type IgnoreRule = Callable[[str], bool]


def list_git_ignored(root: Path) -> frozenset[str] | None:
    """
    The paths below the root that git ignores, relative to it: untracked files and folders that .gitignore, nested
    .gitignore files, .git/info/exclude or the global excludes name. A folder is named with a trailing `/`, not its
    files. A tracked file is never ignored. None if the root is not in a git work tree or git is missing.
    """
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"],
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if done.returncode != 0:
        return None
    return frozenset(name for name in done.stdout.decode().split("\0") if name)


def read_ignore_rules(root: Path) -> IgnoreRule:
    """
    Whether a relative POSIX path below the root is ignored; a folder ends with `/`. In a git work tree git
    decides. Otherwise the .gitignore files of the root and of the folders below it decide: the deepest one that
    matches wins.
    """
    match list_git_ignored(root):
        case frozenset() as ignored:
            return ignored.__contains__
        case None:
            pass
    specs: dict[PurePosixPath, GitIgnoreSpec | None] = {}

    def spec_of(folder: PurePosixPath) -> GitIgnoreSpec | None:
        if folder not in specs:
            path = root / folder / ".gitignore"
            specs[folder] = (
                GitIgnoreSpec.from_lines(path.read_text(errors="replace").splitlines()) if path.is_file() else None
            )
        return specs[folder]

    def is_ignored(name: str) -> bool:
        parts = name.removesuffix("/").split("/")
        suffix = "/" if name.endswith("/") else ""
        checks = (
            (spec, "/".join(parts[depth:]) + suffix)
            for depth in reversed(range(len(parts)))
            if (spec := spec_of(PurePosixPath(*parts[:depth]))) is not None
        )
        return next((include for spec, name in checks if (include := spec.check_file(name).include) is not None), False)

    return is_ignored


def walk_files(root: Path) -> Iterator[PurePosixPath]:
    """Relative paths of the files below the root, outside excluded, dot and ignored directories, and not ignored."""
    yield from survey_files(root).files


def survey_files(root: Path) -> Survey:
    """
    The walk of `walk_files`, with what it leaves out: the excluded and dot folders it does not enter, and the
    folders and files that are ignored.
    """
    excluded_names = list_excluded_directories()
    is_ignored = read_ignore_rules(root)
    files: list[PurePosixPath] = []
    excluded: list[PurePosixPath] = []
    ignored_folders: list[PurePosixPath] = []
    ignored_files: list[PurePosixPath] = []
    for directory, directories, names in root.walk():
        relative = PurePosixPath(directory.relative_to(root).as_posix())
        entered: list[str] = []
        for name in sorted(directories):
            if name.startswith(".") or name in excluded_names:
                excluded.append(relative / name)
            elif is_ignored(f"{relative / name}/"):
                ignored_folders.append(relative / name)
            else:
                entered.append(name)
        directories[:] = entered
        for name in sorted(names):
            (ignored_files if is_ignored(str(relative / name)) else files).append(relative / name)
    return Survey(tuple(files), tuple(excluded), tuple(ignored_folders), tuple(ignored_files))


def read_generated_attributes(root: Path, names: Sequence[str]) -> dict[str, bool]:
    """
    The `linguist-generated` git attribute of each relative path that sets it: True when set or true, False when
    unset or false. Empty if the root is not in a git work tree or git is missing.
    """
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "check-attr", "-z", "--stdin", "linguist-generated"],
            input="\0".join(names).encode(),
            capture_output=True,
            check=False,
        )
    except OSError:
        return {}
    if done.returncode != 0:
        return {}
    fields = done.stdout.decode().split("\0")
    return {
        path: value in ("set", "true")
        for path, value in zip(fields[0::3], fields[2::3], strict=False)
        if value in ("set", "true", "unset", "false")
    }


def has_generated_header(path: Path) -> bool:
    """
    Whether the header of the file, its lines before the first blank one, carries a generated marker: `@generated`
    (the marker Cargo, Poetry and Meta tools write) or `DO NOT EDIT` (Go's `Code generated ... DO NOT EDIT.` rule,
    go.dev/s/generatedcode, also written by protoc and yarn). Reads no line after the header.
    """
    marker = re.compile(rb"(?:^|\W)@generated\b|\bDO NOT EDIT\b")
    try:
        with path.open("rb") as stream:
            return any(marker.search(line) for line in takewhile(bytes.strip, stream))
    except OSError:
        return False


@dataclass(frozen=True)
class RepoListing:
    """
    Files below a folder, the folders below it that the walk did not enter and the files it ignored, and the files
    that are machine-generated.
    """

    files: tuple[PurePosixPath, ...]
    skipped: tuple[PurePosixPath, ...]
    generated: tuple[PurePosixPath, ...]


def is_generated(
    root: Path, path: PurePosixPath, generated_names: frozenset[str], attributes: Mapping[str, bool]
) -> bool:
    """
    The `linguist-generated` attribute decides when a .gitattributes sets it. Otherwise a file is generated when its
    name is one of `generated_names` or its header carries a generated marker.
    """
    match attributes.get(path.as_posix()):
        case bool() as stated:
            return stated
        case None:
            return path.name in generated_names or has_generated_header(root / path)


def list_files_below(root: Path, folder: PurePosixPath | None, generated_names: frozenset[str]) -> RepoListing:
    """
    Relative paths of the files below the root, or below one folder of it, and what was skipped: the excluded, dot
    and ignored folders that were not entered, then the files that .gitignore ignores. A named folder is entered
    even if excluded or ignored. Machine-generated files, see `is_generated`, are listed apart. Reads the header of
    each file that git attributes do not decide.
    """
    excluded = list_excluded_directories()
    is_ignored = read_ignore_rules(root)
    found: list[PurePosixPath] = []
    skipped: list[PurePosixPath] = []
    ignored_files: list[PurePosixPath] = []
    for directory, directories, names in (root if folder is None else root / folder).walk():
        relative = PurePosixPath(directory.relative_to(root).as_posix())
        left = {
            name
            for name in directories
            if name.startswith(".") or name in excluded or is_ignored(f"{relative / name}/")
        }
        skipped.extend(relative / name for name in sorted(left))
        directories[:] = sorted(name for name in directories if name not in left)
        for name in sorted(names):
            (ignored_files if is_ignored(str(relative / name)) else found).append(relative / name)
    attributes = read_generated_attributes(root, [path.as_posix() for path in found])
    generated = {path for path in found if is_generated(root, path, generated_names, attributes)}
    return RepoListing(
        tuple(path for path in found if path not in generated),
        (*skipped, *ignored_files),
        tuple(path for path in found if path in generated),
    )


def split_name_words(name: str) -> list[str]:
    """Lowercase words of a name in snake, kebab or camel case."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return [word for word in re.split(r"[^a-z0-9]+", spaced.casefold()) if len(word) > 1 and not word.isdigit()]


def join_names(names: Sequence[str]) -> str:
    """The names as they stand at the start of a dataset key's path."""
    return "/".join(escaped_name(name) for name in names)


def parse_owner(text: str | None) -> str | None:
    """Stripped; empty is none."""
    return (text or "").strip() or None


def track(
    connection: Connection,
    project: str,
    key: str,
    kind: str,
    root: Path | None,
    catalog_path: Path | None,
    patterns: Sequence[str] | None,
    owner: str | None,
    now: AwareDatetime,
    scopes: Sequence[str] | None = None,
    path: Path | None = None,
) -> None:
    """
    Add or update. Any item keeps its earlier patterns, rows file, owner and scopes when none is given. An empty
    pattern list clears the patterns, an empty scope list the scopes.
    """
    added = insert(orm.Tracked).values(
        project=project,
        key=key,
        kind=kind,
        root=None if root is None else str(root),
        path=None if path is None else str(path),
        catalog_path=None if catalog_path is None else str(catalog_path),
        patterns=None if patterns is None else list(patterns),
        owner=owner,
        scopes=None if scopes is None else list(scopes),
        added=utc_text(now),
        untracked=None,
    )
    connection.execute(
        added.on_conflict_do_update(
            index_elements=[orm.Tracked.project, orm.Tracked.key],
            set_={
                "root": added.excluded.root,
                "kind": added.excluded.kind,
                "path": added.excluded.path,
                "catalog_path": func.coalesce(added.excluded.catalog_path, orm.Tracked.catalog_path),
                "patterns": func.coalesce(added.excluded.patterns, orm.Tracked.patterns),
                "owner": func.coalesce(added.excluded.owner, orm.Tracked.owner),
                "scopes": func.coalesce(added.excluded.scopes, orm.Tracked.scopes),
                "untracked": None,
            },
        )
    )


def read_tracked(connection: Connection, project: str) -> list[TrackedItem]:
    rows = connection.execute(
        select(
            orm.Tracked.key,
            orm.Tracked.kind,
            orm.Tracked.root,
            orm.Tracked.catalog_path,
            orm.Tracked.patterns,
            orm.Tracked.owner,
            orm.Tracked.scopes,
            orm.Tracked.path,
        )
        .where(orm.Tracked.project == project, orm.Tracked.untracked.is_(None))
        .order_by(orm.Tracked.key)
    )
    return [
        TrackedItem(
            key=key,
            kind=kind,
            root=None if root is None else Path(root),
            catalog_path=None if catalog_path is None else Path(catalog_path),
            patterns=tuple(patterns or ()) or None,
            owner=owner,
            scopes=tuple(scopes or ()),
            path=None if path is None else Path(path),
        )
        for key, kind, root, catalog_path, patterns, owner, scopes, path in rows
    ]


def write_connections(
    connection: Connection, project: str, mapped: Sequence[MappedConnection], now: AwareDatetime
) -> None:
    """Add, or replace by codebase and identifier."""
    for item in mapped:
        values = {"system": item.system, "scope": item.scope, "note": item.note, "written": utc_text(now)}
        match item.codebase:
            case None:
                added = insert(orm.Connection).values(project=project, identifier=item.identifier, **values)
                key = [orm.Connection.project, orm.Connection.identifier]
            case codebase:
                added = insert(orm.CodebaseConnection).values(
                    project=project, codebase=codebase, identifier=item.identifier, **values
                )
                key = [
                    orm.CodebaseConnection.project,
                    orm.CodebaseConnection.codebase,
                    orm.CodebaseConnection.identifier,
                ]
        connection.execute(
            added.on_conflict_do_update(index_elements=key, set_={name: added.excluded[name] for name in values})
        )


def read_connections(connection: Connection, project: str) -> list[MappedConnection]:
    """Every connection of the project: those of every repo first, then each repo's own."""
    shared = connection.execute(
        select(orm.Connection.identifier, orm.Connection.system, orm.Connection.scope, orm.Connection.note)
        .where(orm.Connection.project == project)
        .order_by(orm.Connection.identifier)
    )
    own = connection.execute(
        select(
            orm.CodebaseConnection.identifier,
            orm.CodebaseConnection.system,
            orm.CodebaseConnection.scope,
            orm.CodebaseConnection.note,
            orm.CodebaseConnection.codebase,
        )
        .where(orm.CodebaseConnection.project == project)
        .order_by(orm.CodebaseConnection.codebase, orm.CodebaseConnection.identifier)
    )
    return [
        *(
            MappedConnection(identifier=identifier, system=system, scope=scope, note=note)
            for identifier, system, scope, note in shared
        ),
        *(
            MappedConnection(identifier=identifier, system=system, scope=scope, note=note, codebase=codebase)
            for identifier, system, scope, note, codebase in own
        ),
    ]


def connections_in(mapped: Sequence[MappedConnection], codebase: str | None) -> dict[str, MappedConnection]:
    """
    What each identifier reaches in the code of one repo: the repo's own connection, else the one of every repo.
    None: code of no tracked repo, which has only the connections of every repo.
    """
    shared = {item.identifier: item for item in mapped if item.codebase is None}
    own = {item.identifier: item for item in mapped if codebase is not None and item.codebase == codebase}
    return dict(sorted((shared | own).items()))


def delete_connections(connection: Connection, project: str, codebase: str | None, identifiers: Sequence[str]) -> int:
    """Of one repo. None: those of every repo."""
    match codebase:
        case None:
            statement = delete(orm.Connection).where(
                orm.Connection.project == project, orm.Connection.identifier.in_(identifiers)
            )
        case _:
            statement = delete(orm.CodebaseConnection).where(
                orm.CodebaseConnection.project == project,
                orm.CodebaseConnection.codebase == codebase,
                orm.CodebaseConnection.identifier.in_(identifiers),
            )
    return connection.execute(statement).rowcount


def untrack(connection: Connection, project: str, key: str, now: AwareDatetime) -> bool:
    """False when the key is not tracked."""
    done = connection.execute(
        update(orm.Tracked)
        .where(orm.Tracked.project == project, orm.Tracked.key == key, orm.Tracked.untracked.is_(None))
        .values(untracked=utc_text(now))
    )
    return done.rowcount > 0


def read_source_paths(connection: Connection) -> list[SourcePath]:
    """The key and the directory or file of each source that a project tracks: repos, document sources, transcripts."""
    rows = connection.execute(
        select(orm.Tracked.key, func.coalesce(orm.Tracked.root, orm.Tracked.path))
        .where(orm.Tracked.untracked.is_(None), func.coalesce(orm.Tracked.root, orm.Tracked.path).is_not(None))
        .order_by(orm.Tracked.key, orm.Tracked.project)
    )
    return [SourcePath(key=key, path=Path(path)) for key, path in rows]


def read_withdrawn_keys(connection: Connection) -> frozenset[str]:
    """Keys that a project untracked and that no project tracks."""
    tracked = select(orm.Tracked.key).where(orm.Tracked.untracked.is_(None))
    return frozenset(
        connection.scalars(
            select(orm.Tracked.key).where(orm.Tracked.untracked.is_not(None), orm.Tracked.key.not_in(tracked))
        )
    )


def list_document_folders(key: str) -> tuple[str, ...]:
    """Document folders of a tracked thing."""
    kind, name = key.split(":", 1)
    match kind:
        case "system":
            return (key, f"catalog/{name}", f"dataset:{name}")
        case _:
            return (key,)


def read_concepts(connection: Connection) -> list[tuple[str, str | None]]:
    """Declared concepts with their definitions. A concept declared without one has none."""
    rows = connection.execute(
        select(orm.Thing.key, func.json_extract(orm.Claim.record, "$.statement.definition"))
        .join(orm.Claim, orm.Claim.id == orm.Thing.claim)
        .where(orm.Thing.kind == "concept")
        .order_by(orm.Thing.key)
    )
    return [(key, definition) for key, definition in rows]


def count_field_words(connection: Connection, limit: int) -> list[tuple[str, int]]:
    """The most common words of declared field names."""
    names = connection.scalars(select(orm.Thing.name).where(orm.Thing.kind == "field"))
    return Counter(word for name in names for word in split_name_words(name)).most_common(limit)


def list_glossary_documents(connection: Connection) -> list[str]:
    """Held documents whose file name looks like a glossary."""
    documents = connection.scalars(
        select(orm.Document.document).where(orm.Document.text != "").distinct().order_by(orm.Document.document)
    )
    return [document for document in documents if is_glossary_like(PurePosixPath(document).name)]


@dataclass(frozen=True)
class StoredSummary:
    digest: str
    summary: str


def digest_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_summaries(connection: Connection, key: str) -> dict[str, StoredSummary]:
    """The stored summaries of a repo by relative path."""
    rows = connection.execute(
        select(orm.FileSummary.path, orm.FileSummary.digest, orm.FileSummary.summary).where(orm.FileSummary.key == key)
    )
    return {path: StoredSummary(digest, summary) for path, digest, summary in rows}


def delete_summaries(connection: Connection, keys: Sequence[str]) -> int:
    """Delete the stored file summaries of the repos. The count of summaries."""
    return connection.execute(delete(orm.FileSummary).where(orm.FileSummary.key.in_(keys))).rowcount


def write_summaries(
    connection: Connection, key: str, summaries: Mapping[str, StoredSummary], now: AwareDatetime
) -> None:
    """Add or replace the summary of each path."""
    if not summaries:
        return
    added = insert(orm.FileSummary).values(
        [
            {"key": key, "path": path, "digest": stored.digest, "summary": stored.summary, "written": utc_text(now)}
            for path, stored in summaries.items()
        ]
    )
    connection.execute(
        added.on_conflict_do_update(
            index_elements=[orm.FileSummary.key, orm.FileSummary.path],
            set_={
                "digest": added.excluded.digest,
                "summary": added.excluded.summary,
                "written": added.excluded.written,
            },
        )
    )
