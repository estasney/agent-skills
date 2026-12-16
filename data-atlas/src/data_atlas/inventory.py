import hashlib
import json
import os
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from enum import StrEnum
from itertools import batched
from pathlib import Path
from typing import Literal, Protocol

from pathspec import GitIgnoreSpec
from pydantic import BaseModel, ConfigDict, JsonValue, NonNegativeInt, PositiveInt, ValidationError

type Kind = Literal["file", "dir", "link"]


class ModelReason(StrEnum):
    SOURCE = "source"
    DOC = "doc"
    CONFIG = "config"
    DATA = "data"
    GENERATED = "generated"
    VENDORED = "vendored"
    LOCKFILE = "lockfile"
    TEST_DATA = "test-data"
    ASSET = "asset"
    UNKNOWN = "unknown"


class ServerReason(StrEnum):
    GITIGNORE = "gitignore"
    VCS = "vcs"
    UNREADABLE = "unreadable"
    EMPTY = "empty"
    DUPLICATE = "duplicate"
    UNDECIDED = "undecided"


type Reason = ModelReason | ServerReason


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Seen(Strict):
    path: str
    kind: Kind
    size: int | None
    binary: bool


class Tool(Strict):
    name: str
    input_schema: dict[str, JsonValue]


class Entry(Strict):
    path: str
    kind: Kind
    size: int | None
    sha256: str | None
    binary: bool
    reason: Reason
    keep: bool
    by: Literal["server", "model"]
    same_as: str | None = None


class Header(Strict):
    location: str
    time: datetime
    model: str
    counts: dict[Reason, int]


class Inventory(Strict):
    header: Header
    entries: list[Entry]


class Formats(Strict):
    magic: dict[str, ModelReason] = {
        "50415231": ModelReason.DATA,
        "53514c69746520666f726d6174203300": ModelReason.DATA,
        "4f626a01": ModelReason.DATA,
        "4f5243": ModelReason.DATA,
        "4152524f5731": ModelReason.DATA,
        "894844460d0a1a0a": ModelReason.DATA,
        "89504e470d0a1a0a": ModelReason.ASSET,
        "ffd8ff": ModelReason.ASSET,
        "47494638": ModelReason.ASSET,
        "52494646": ModelReason.ASSET,
        "00000100": ModelReason.ASSET,
        "774f4646": ModelReason.ASSET,
        "774f4632": ModelReason.ASSET,
        "00010000": ModelReason.ASSET,
        "4f54544f": ModelReason.ASSET,
        "7f454c46": ModelReason.ASSET,
        "4d5a": ModelReason.ASSET,
        "cffaedfe": ModelReason.ASSET,
        "feedfacf": ModelReason.ASSET,
        "cafebabe": ModelReason.ASSET,
    }
    names: dict[str, ModelReason] = dict.fromkeys(
        (
            "uv.lock",
            "poetry.lock",
            "pdm.lock",
            "Pipfile.lock",
            "package-lock.json",
            "npm-shrinkwrap.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "bun.lockb",
            "bun.lock",
            "Cargo.lock",
            "Gemfile.lock",
            "composer.lock",
            "go.sum",
            "flake.lock",
            "packages.lock.json",
            "mix.lock",
            "pubspec.lock",
            "Podfile.lock",
            "Package.resolved",
        ),
        ModelReason.LOCKFILE,
    )
    extensions: dict[str, ModelReason] = {
        **dict.fromkeys(
            (".parquet", ".sqlite", ".sqlite3", ".db", ".csv", ".tsv", ".feather", ".arrow", ".avro", ".orc", ".h5"),
            ModelReason.DATA,
        ),
        **dict.fromkeys(
            (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".svg"),
            ModelReason.ASSET,
        ),
        **dict.fromkeys((".woff", ".woff2", ".ttf", ".otf", ".eot"), ModelReason.ASSET),
        **dict.fromkeys((".exe", ".dll", ".so", ".dylib"), ModelReason.ASSET),
        **dict.fromkeys((".pyc", ".pyo", ".o", ".obj", ".class"), ModelReason.GENERATED),
    }


def known(name: str, head: bytes, formats: Formats) -> ModelReason | None:
    by_magic = [reason for magic, reason in formats.magic.items() if head.startswith(bytes.fromhex(magic))]
    lowered = name.lower()
    by_extension = sorted(
        ((len(suffix), reason) for suffix, reason in formats.extensions.items() if lowered.endswith(suffix.lower())),
        reverse=True,
    )
    match (by_magic, formats.names.get(name), by_extension):
        case ([reason, *_], _, _):
            return reason
        case ([], str(reason), _):
            return reason
        case ([], None, [(_, reason), *_]):
            return reason
        case _:
            return None


class SurveySettings(Strict):
    batch: PositiveInt = 50
    formats: Formats = Formats()
    retries: NonNegativeInt = 1
    keep: dict[Reason, bool] = {
        **{
            reason: reason
            in {ModelReason.SOURCE, ModelReason.DOC, ModelReason.CONFIG, ModelReason.DATA, ModelReason.UNKNOWN}
            for reason in ModelReason
        },
        **{reason: reason is ServerReason.UNDECIDED for reason in ServerReason},
    }


class Classifier(Protocol):
    model: str

    def __call__(self, batch: list[Seen], tool: Tool) -> JsonValue: ...


class Found(Strict):
    path: str
    kind: Kind
    size: int | None = None
    sha256: str | None = None
    binary: bool = False
    fact: ServerReason | None = None
    known: ModelReason | None = None


type Rules = tuple[tuple[str, GitIgnoreSpec], ...]


def spec(path: Path) -> GitIgnoreSpec | None:
    try:
        return GitIgnoreSpec.from_lines(path.read_text(errors="replace").splitlines())
    except OSError:
        return None


def rules_of(folder: Path, rel: str, rules: Rules) -> Rules:
    found = [spec(folder / ".git" / "info" / "exclude"), spec(folder / ".gitignore")]
    return rules + tuple((rel, each) for each in found if each is not None)


def ignored(rel: str, rules: Rules, *, folder: bool) -> bool:
    decided = None
    for base, each in rules:
        inside = rel.removeprefix(f"{base}/") if base else rel
        if base and inside == rel:
            continue
        match each.check_file(f"{inside}/" if folder else inside).include:
            case None:
                pass
            case verdict:
                decided = verdict
    return decided is True


def readable(name: str) -> bool:
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


def content(path: Path) -> tuple[int, str, bytes]:
    digest = hashlib.sha256()
    size = 0
    head = b""
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            head = head or chunk[:8192]
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest(), head


def look(path: Path, rel: str, rules: Rules, formats: Formats) -> Iterator[Found]:
    try:
        stat = path.lstat()
    except OSError:
        yield Found(path=rel, kind="file", fact=ServerReason.UNREADABLE)
        return
    match (path.is_symlink(), path.is_dir(), path.name):
        case (False, True, ".git"):
            yield Found(path=rel, kind="dir", fact=ServerReason.VCS)
        case (True, _, _):
            gone = not path.exists()
            fact = (
                ServerReason.GITIGNORE
                if ignored(rel, rules, folder=False)
                else ServerReason.UNREADABLE
                if gone
                else None
            )
            yield Found(path=rel, kind="link", size=stat.st_size, fact=fact)
        case (False, True, _) if ignored(rel, rules, folder=True):
            yield Found(path=rel, kind="dir", fact=ServerReason.GITIGNORE)
        case (False, True, _):
            yield from walk(path, rel, rules, formats)
        case _ if ignored(rel, rules, folder=False):
            yield Found(path=rel, kind="file", size=stat.st_size, fact=ServerReason.GITIGNORE)
        case _:
            try:
                size, sha256, head = content(path)
            except OSError:
                yield Found(path=rel, kind="file", size=stat.st_size, fact=ServerReason.UNREADABLE)
                return
            yield Found(
                path=rel,
                kind="file",
                size=size,
                sha256=sha256,
                binary=b"\0" in head,
                fact=ServerReason.EMPTY if size == 0 else None,
                known=known(path.name, head, formats),
            )


def walk(folder: Path, rel: str, rules: Rules, formats: Formats) -> Iterator[Found]:
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        yield Found(path=rel, kind="dir", fact=ServerReason.UNREADABLE)
        return
    inner = rules_of(folder, rel, rules)
    for name in names:
        shown = name.encode(errors="surrogateescape").decode(errors="backslashreplace")
        child = f"{rel}/{shown}" if rel else shown
        match readable(name):
            case False:
                yield Found(
                    path=child, kind="dir" if (folder / name).is_dir() else "file", fact=ServerReason.UNREADABLE
                )
            case True:
                yield from look(folder / name, child, inner, formats)


def duplicates(found: list[Found]) -> list[tuple[Found, str | None]]:
    first: dict[str, str] = {}
    marked: list[tuple[Found, str | None]] = []
    for each in found:
        match (each.fact, each.sha256):
            case (None, str(sha256)) if sha256 in first:
                marked.append((each.model_copy(update={"fact": ServerReason.DUPLICATE}), first[sha256]))
            case (None, str(sha256)):
                first[sha256] = each.path
                marked.append((each, None))
            case _:
                marked.append((each, None))
    return marked


class Tag(Strict):
    entry: str
    reason: ModelReason


class Tags(Strict):
    tags: list[Tag]


def form(batch: list[Seen]) -> Tool:
    tag: dict[str, JsonValue] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["entry", "reason"],
        "properties": {
            "entry": {"enum": [each.path for each in batch]},
            "reason": {"enum": [reason.value for reason in ModelReason]},
        },
    }
    tags: dict[str, JsonValue] = {"type": "array", "minItems": len(batch), "maxItems": len(batch), "items": tag}
    return Tool(
        name="tag",
        input_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["tags"],
            "properties": {"tags": tags},
        },
    )


def classify(batch: list[Found], classifier: Classifier, retries: int) -> dict[str, ModelReason]:
    seen = [Seen(path=each.path, kind=each.kind, size=each.size, binary=each.binary) for each in batch]
    tool = form(seen)
    paths = {each.path for each in seen}
    for _ in range(retries + 1):
        try:
            filled = Tags.model_validate_json(json.dumps(classifier(seen, tool)))
        except ValidationError:
            continue
        reasons = {tag.entry: tag.reason for tag in filled.tags}
        if len(filled.tags) == len(paths) and reasons.keys() == paths:
            return reasons
    return {}


def reason_of(found: Found, decided: dict[str, ModelReason]) -> Reason:
    match (found.fact, found.known, decided.get(found.path)):
        case (str(fact), _, _):
            return fact
        case (None, str(reason), _) | (None, None, str(reason)):
            return reason
        case _:
            return ServerReason.UNDECIDED


def survey(location: str | Path, classifier: Classifier, settings: SurveySettings | None = None) -> Inventory:
    chosen = settings or SurveySettings()
    root = Path(location)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    found = duplicates(sorted(walk(root, "", (), chosen.formats), key=lambda each: each.path))
    pending = [each for each, _ in found if each.fact is None and each.known is None]
    decided: dict[str, ModelReason] = {}
    for batch in batched(pending, chosen.batch):
        decided |= classify(list(batch), classifier, chosen.retries)
    entries = [
        Entry(
            path=each.path,
            kind=each.kind,
            size=each.size,
            sha256=each.sha256,
            binary=each.binary,
            reason=reason,
            keep=chosen.keep.get(reason, False),
            by="model" if each.path in decided else "server",
            same_as=earlier,
        )
        for each, earlier in found
        for reason in [reason_of(each, decided)]
    ]
    counts = Counter(entry.reason for entry in entries)
    return Inventory(
        header=Header(
            location=str(root.resolve()),
            time=datetime.now(UTC),
            model=classifier.model,
            counts={reason: counts[reason] for reason in chosen.keep},
        ),
        entries=entries,
    )
