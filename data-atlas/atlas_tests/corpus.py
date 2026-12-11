import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict
from rdflib import Dataset

from . import compare


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(Strict):
    path: str
    kind: str
    language: str
    sha256: str
    served_as: str | None = None


class Expectation(Strict):
    file: str
    distinct: list[list[str]] = []
    count: list[str] = []


class Expect(Strict):
    required: list[Expectation] = []
    alternatives: list[list[Expectation]] = []
    forbidden: list[Expectation] = []
    once: list[Expectation] = []


class Case(Strict):
    criteria: list[str]
    sources: list[Source]
    reads: list[list[str]] = []
    expect: Expect
    absent_literals: list[str] = []
    settings: dict[str, str] = {}


@dataclass(frozen=True)
class Loaded:
    name: str
    root: Path
    case: Case

    def document(self, expectation: Expectation) -> Dataset:
        return compare.load(self.root / expectation.file)

    def expectations(self) -> list[Expectation]:
        expect = self.case.expect
        return [
            *expect.required,
            *(entry for group in expect.alternatives for entry in group),
            *expect.forbidden,
            *expect.once,
        ]

    def baseline(self) -> list[Expectation]:
        expect = self.case.expect
        return [*expect.required, *(group[0] for group in expect.alternatives)]

    def batches(self) -> list[list[str]]:
        return self.case.reads or [[source.path for source in self.case.sources]]

    def text(self, path: str) -> str:
        return (self.root / path).read_bytes().decode("utf-8", errors="ignore")

    def digest(self, path: str) -> str:
        return hashlib.sha256((self.root / path).read_bytes()).hexdigest()

    def resolve(self, identifier: str) -> list[str]:
        return [source.path for source in self.case.sources if identifier.endswith(source.served_as or source.path)]


def corpus_root() -> Path:
    return Path(__file__).resolve().parents[1] / "corpus"


def load_cases() -> dict[str, Loaded]:
    return {
        path.parent.name: Loaded(path.parent.name, path.parent, Case.model_validate(json.loads(path.read_text())))
        for path in sorted(corpus_root().glob("*/case.json"))
    }


def output_dir() -> Path | None:
    match os.environ.get("ATLAS_OUTPUT"):
        case None | "":
            return None
        case found:
            return Path(found)


def produced(loaded: Loaded) -> Dataset:
    match output_dir():
        case None:
            return compare.merge(loaded.document(entry) for entry in loaded.baseline())
        case directory:
            return compare.load(directory / f"{loaded.name}.jsonld")
