import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pydantic import AwareDatetime
from sqlalchemy import Connection, func, select, update
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import BareName, parse_bare_name
from agent_skills_mcp.atlas.queries.writes import utc_text
from agent_skills_mcp.models.base import parse_slug


@dataclass(frozen=True)
class TrackedItem:
    key: str
    root: Path | None
    catalog_path: Path | None
    patterns: tuple[str, ...]
    owner: str | None


@dataclass(frozen=True)
class FileCount:
    """Files of a tracked repo against the revisions the atlas holds."""

    new: int
    changed: int
    unchanged: int
    lines: int
    characters: int


def list_default_patterns() -> tuple[str, ...]:
    """Files that hold logic about data."""
    return (
        "**/*.sql",
        "**/*.yml",
        "**/*.yaml",
        "**/models.py",
        "**/models/**/*.py",
        "**/models/**/*.rb",
        "**/models/**/*.ts",
        "**/models/**/*.java",
        "**/models/**/*.go",
        "**/entities/**/*.java",
        "**/entities/**/*.ts",
        "**/migrations/**/*.py",
        "**/db/migrate/**/*.rb",
        "**/db/schema.rb",
        "**/*.prisma",
        "**/dags/**/*.py",
        "**/jobs/**/*.py",
        "**/pipelines/**/*.py",
        "**/*.avsc",
        "**/*.proto",
        "**/*.graphql",
        "**/*.schema.json",
        "**/schemas/**/*.json",
        "**/*[Gg]lossary*",
        "**/*[Dd]ictionary*",
    )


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


def walk_files(root: Path) -> Iterator[PurePosixPath]:
    """Relative paths of the files below the root, outside excluded directories."""
    excluded = list_excluded_directories()
    for directory, directories, files in root.walk():
        directories[:] = sorted(name for name in directories if not name.startswith(".") and name not in excluded)
        yield from (PurePosixPath((directory / name).relative_to(root).as_posix()) for name in sorted(files))


def split_name_words(name: str) -> list[str]:
    """Lowercase words of a name in snake, kebab or camel case."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return [word for word in re.split(r"[^a-z0-9]+", spaced.casefold()) if len(word) > 1 and not word.isdigit()]


def parse_owner(text: str | None) -> str | None:
    """Stripped; empty is none."""
    return (text or "").strip() or None


def track(
    connection: Connection,
    project: str,
    key: str,
    root: Path | None,
    catalog_path: Path | None,
    patterns: Sequence[str] | None,
    owner: str | None,
    now: AwareDatetime,
) -> None:
    """
    Add or update. No patterns: the default ones. A source keeps its earlier rows file, and any item its earlier
    owner, when none is given.
    """
    added = insert(orm.Tracked).values(
        project=project,
        key=key,
        root=None if root is None else str(root),
        catalog_path=None if catalog_path is None else str(catalog_path),
        patterns=None if patterns is None else list(patterns),
        owner=owner,
        added=utc_text(now),
        untracked=None,
    )
    connection.execute(
        added.on_conflict_do_update(
            index_elements=[orm.Tracked.project, orm.Tracked.key],
            set_={
                "root": added.excluded.root,
                "catalog_path": func.coalesce(added.excluded.catalog_path, orm.Tracked.catalog_path),
                "patterns": added.excluded.patterns,
                "owner": func.coalesce(added.excluded.owner, orm.Tracked.owner),
                "untracked": None,
            },
        )
    )


def read_tracked(connection: Connection, project: str) -> list[TrackedItem]:
    rows = connection.execute(
        select(orm.Tracked.key, orm.Tracked.root, orm.Tracked.catalog_path, orm.Tracked.patterns, orm.Tracked.owner)
        .where(orm.Tracked.project == project, orm.Tracked.untracked.is_(None))
        .order_by(orm.Tracked.key)
    )
    return [
        TrackedItem(
            key=key,
            root=None if root is None else Path(root),
            catalog_path=None if catalog_path is None else Path(catalog_path),
            patterns=list_default_patterns() if patterns is None else tuple(patterns),
            owner=owner,
        )
        for key, root, catalog_path, patterns, owner in rows
    ]


def untrack(connection: Connection, project: str, key: str, now: AwareDatetime) -> bool:
    """False when the key is not tracked."""
    done = connection.execute(
        update(orm.Tracked)
        .where(orm.Tracked.project == project, orm.Tracked.key == key, orm.Tracked.untracked.is_(None))
        .values(untracked=utc_text(now))
    )
    return done.rowcount > 0


def list_document_folders(key: str) -> tuple[str, ...]:
    """Document folders of a tracked thing."""
    kind, name = key.split(":", 1)
    match kind:
        case "system":
            return (key, f"catalog/{name}", f"dataset:{name}")
        case _:
            return (key,)


def read_concepts(connection: Connection) -> list[tuple[str, str]]:
    """Declared concepts with their definitions."""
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
