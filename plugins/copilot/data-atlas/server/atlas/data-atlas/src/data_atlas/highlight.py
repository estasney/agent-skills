import hashlib
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from data_atlas.inventory import load, resolved
from data_atlas.settings import Settings, read


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(Closed):
    path: str
    sha256: str


class TextQuoteSelector(Closed):
    type: Literal["TextQuoteSelector"] = "TextQuoteSelector"
    exact: str
    prefix: str
    suffix: str


class TextPositionSelector(Closed):
    type: Literal["TextPositionSelector"] = "TextPositionSelector"
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class Highlight(Closed):
    type: Literal["Annotation"] = "Annotation"
    source: Source
    quote: TextQuoteSelector
    position: TextPositionSelector
    layer: Literal[1] = 1


class Decision(Closed):
    kind: str
    by: Literal["model"] = "model"


class Highlighted(Closed):
    entry: str
    source: Source
    highlights: list[Highlight]
    kind: Decision | None = None


class Stored(Closed):
    location: str
    files: list[Highlighted]


class Form(Closed):
    entry: str
    highlights: list[str]


class Next(Closed):
    form: Form | None
    left: int


class Refused(ValueError):
    pass


def before(text: str, words: int) -> str:
    match re.search(rf"(?:(?<!\S)\S+\s+){{0,{words}}}\Z", text[-400:]):
        case re.Match() as found:
            return found.group()
        case None:
            return ""


def after(text: str, words: int) -> str:
    match re.match(rf"(?:\s+\S+){{0,{words}}}", text[:400]):
        case re.Match() as found:
            return found.group()
        case None:
            return ""


def layer_one(source: Source, text: str, words: int) -> list[Highlight]:
    return [
        Highlight(
            source=source,
            quote=TextQuoteSelector(
                exact=run.group(1),
                prefix=before(text[: run.start(1)], words),
                suffix=after(text[run.end(1) :], words),
            ),
            position=TextPositionSelector(start=run.start(1), end=run.end(1)),
        )
        for run in re.finditer(r"(?m)^[^\S\n]*(\S(?:[^\n]*\S)?(?:[^\S\n]*\n[^\S\n]*\S(?:[^\n]*\S)?)*)", text)
    ]


def highlighted(root: Path, entry: str, words: int) -> Highlighted:
    raw = (root / entry).read_bytes()
    source = Source(path=entry, sha256=hashlib.sha256(raw).hexdigest())
    return Highlighted(entry=entry, source=source, highlights=layer_one(source, raw.decode(errors="replace"), words))


def store_path(workspace: Path, location: Path) -> Path:
    key = hashlib.sha256(str(resolved(location)).encode()).hexdigest()[:16]
    return workspace / "highlights" / f"{key}.json"


def save(workspace: Path, stored: Stored) -> None:
    path = store_path(workspace, Path(stored.location))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stored.model_dump_json(indent=1))


def stored(workspace: Path, location: Path) -> Stored:
    path = store_path(workspace, location)
    match path.is_file():
        case True:
            return Stored.model_validate_json(path.read_text())
        case False:
            return Stored(location=str(resolved(location)), files=[])


def kept(workspace: Path, location: Path, settings: Settings) -> list[str]:
    rows = load(workspace, location).rows
    blank = [row.entry for row in rows if row.reason is None]
    if blank:
        raise Refused(f"inventory not complete, no reason for: {blank}")
    return [row.entry for row in rows if row.reason in settings.keep]


def highlight(workspace: Path, location: Path) -> Stored:
    root = resolved(location)
    settings = read(workspace)
    before_now = stored(workspace, root)
    done = {each.entry for each in before_now.files}
    added = [
        highlighted(root, entry, settings.context_words)
        for entry in kept(workspace, root, settings)
        if entry not in done
    ]
    result = before_now.model_copy(update={"files": [*before_now.files, *added]})
    save(workspace, result)
    return result


def next_form(workspace: Path, location: Path) -> Next:
    waiting = [each for each in highlight(workspace, location).files if each.kind is None]
    match waiting:
        case [first, *_]:
            return Next(
                form=Form(entry=first.entry, highlights=[each.quote.exact for each in first.highlights]),
                left=len(waiting),
            )
        case _:
            return Next(form=None, left=0)


def decide(workspace: Path, location: Path, entry: str, kind: str) -> Next:
    kinds = read(workspace).kinds
    if kind not in kinds:
        raise Refused(f"kind {kind!r} is not one of {kinds}; call again with one of them")
    current = highlight(workspace, location)
    match [each for each in current.files if each.entry == entry]:
        case []:
            raise Refused(f"{entry!r} is not a kept file in this location")
        case [Highlighted(kind=Decision())]:
            raise Refused(f"{entry!r} already has a kind")
        case _:
            files = [
                each.model_copy(update={"kind": Decision(kind=kind)}) if each.entry == entry else each
                for each in current.files
            ]
            save(workspace, current.model_copy(update={"files": files}))
    return next_form(workspace, location)
