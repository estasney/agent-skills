import json
import re
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, JsonValue

from data_atlas import export

from .corpus import Loaded


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Ask(Strict):
    name: str
    criteria: list[str]
    view: str
    subject: str | None = None
    as_of: datetime | None = None
    policy: list[str] | None = None
    rows: list[JsonValue] = []
    absent: list[JsonValue] = []
    before: list[tuple[str, str]] = []
    empty: bool = False
    missing: list[str] | None = None
    questions: bool = False
    named_policy: list[str] | None = None
    shape: str | None = None
    same_values_as: str | None = None


class Asks(Strict):
    answers: list[Ask] = []
    reports: list[Ask] = []


def asks_path(loaded: Loaded) -> Path:
    return loaded.root / "asks.json"


def load_asks(loaded: Loaded) -> Asks | None:
    match asks_path(loaded):
        case path if path.is_file():
            return Asks.model_validate(json.loads(path.read_text()))
        case _:
            return None


def ordered() -> set[str]:
    return {"path", "chain"}


def fits(expected: JsonValue, actual: JsonValue, key: str | None = None) -> bool:
    match expected, actual:
        case dict(), dict():
            return all(
                fits(value, actual[name], name) if name in actual else value in (None, False)
                for name, value in expected.items()
            )
        case list(), list() if key == "chains":
            return all(any(fits(item, found, "chain") for found in actual) for item in expected)
        case list(), list() if key in ordered():
            return subsequence(expected, actual)
        case list(), list():
            return all(any(fits(item, found) for found in actual) for item in expected)
        case str(), str():
            return expected in actual
        case bool(), bool():
            return expected == actual
        case None, _:
            return actual in (None, [], "", False)
        case _:
            return expected == actual


def subsequence(expected: list[JsonValue], actual: list[JsonValue]) -> bool:
    remaining = iter(actual)
    return all(any(fits(item, found) for found in remaining) for item in expected)


def first(rows: list[JsonValue], value: str) -> int | None:
    return next((index for index, row in enumerate(rows) if fits({"value": value}, row)), None)


def leaves(value: JsonValue) -> list[JsonValue]:
    match value:
        case dict():
            return [leaf for item in value.values() for leaf in leaves(item)]
        case list():
            return [leaf for item in value for leaf in leaves(item)]
        case _:
            return [value]


def keys(value: JsonValue) -> set[str]:
    match value:
        case dict():
            return set(value) | {name for item in value.values() for name in keys(item)}
        case list():
            return {name for item in value for name in keys(item)}
        case _:
            return set()


def namespaces() -> dict[str, str]:
    return {
        prefix: iri
        for prefix, iri in export.context()["@context"].items()
        if isinstance(iri, str) and iri.startswith("http")
    }


def local_names() -> set[str]:
    text = (Path(__file__).resolve().parents[1] / "schema" / "data-atlas.schema.json").read_text()
    return {name for name in re.findall(r'"[a-z]+:([A-Za-z]+)"', text) if re.search(r"[a-z][A-Z]", name)}


def type_system_names(text: str) -> list[str]:
    prefixes = "|".join(re.escape(prefix) for prefix in namespaces())
    found = re.findall(rf"(?<![\w.-])(?:{prefixes}):[A-Za-z][\w-]*", text)
    found += [iri for iri in namespaces().values() if iri in text]
    found += [name for name in local_names() if re.search(rf"\b{name}\b", text)]
    found += re.findall(r"_:\w+", text)
    found += re.findall(r"\burn:[\w:.-]+", text)
    return found


def plain_problems(dumped: JsonValue) -> list[str]:
    texts = [*(leaf for leaf in leaves(dumped) if isinstance(leaf, str)), *keys(dumped)]
    problems = [name for text in texts for name in type_system_names(text)]
    problems += [f"number {leaf}" for leaf in leaves(dumped) if isinstance(leaf, float)]
    problems += [f"key {name}" for name in keys(dumped) if name.lower() in scored()]
    return problems


def scored() -> set[str]:
    return {"score", "confidence", "weight", "certainty", "probability", "rank_score"}


def row_problems(ask: Ask, dumped: dict[str, JsonValue]) -> list[str]:
    rows = dumped.get("rows")
    match rows:
        case list():
            pass
        case _:
            return [f"{ask.name}: no rows list"]
    problems = [f"{ask.name}: no row fits {row}" for row in ask.rows if not any(fits(row, found) for found in rows)]
    problems += [
        f"{ask.name}: a row fits absent {row}" for row in ask.absent if any(fits(row, found) for found in rows)
    ]
    problems += [f"{ask.name}: rows not empty"] if ask.empty and rows else []
    for earlier, later in ask.before:
        match first(rows, earlier), first(rows, later):
            case int() as one, int() as two if one < two:
                pass
            case one, two:
                problems.append(f"{ask.name}: {earlier!r} at {one} not before {later!r} at {two}")
    return problems


def answer_problems(ask: Ask, dumped: dict[str, JsonValue]) -> list[str]:
    problems = row_problems(ask, dumped)
    missing = dumped.get("missing") or []
    match ask.missing:
        case None:
            pass
        case wanted:
            problems += [] if missing else [f"{ask.name}: nothing missing stated"]
            problems += [f"{ask.name}: missing lacks {text!r}" for text in wanted if not fits([text], missing)]
    problems += [f"{ask.name}: no question"] if ask.questions and not dumped.get("questions") else []
    match ask.named_policy:
        case list() as named if dumped.get("policy") != named:
            problems.append(f"{ask.name}: policy {dumped.get('policy')} is not {named}")
        case _:
            pass
    return problems


def rows_of(dumped: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    match dumped.get("rows"):
        case list() as rows:
            return [row for row in rows if isinstance(row, dict)]
        case _:
            return []


def values(dumped: dict[str, JsonValue]) -> set[str]:
    return {json.dumps(row.get("value"), sort_keys=True) for row in rows_of(dumped)}


def shape(dumped: dict[str, JsonValue]) -> set[frozenset[str]]:
    return {frozenset(row) for row in rows_of(dumped)}


def case_texts(loaded: Loaded) -> str:
    files = [path for path in loaded.root.rglob("*") if path.is_file() and path.name != "asks.json"]
    vocab = Path(__file__).resolve().parents[1] / "vocab"
    return "\n".join(path.read_bytes().decode("utf-8", errors="ignore") for path in [*files, *vocab.glob("*.jsonld")])
