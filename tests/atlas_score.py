"""
Score an atlas store against a reference model: the recall and the precision of its terms, its term assignments and
its derivations. Run as `uv run python -m tests.atlas_score <store file> [reference file]`.
"""

import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import Connection, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import bare_name_form
from agent_skills_mcp.atlas.claims import State
from agent_skills_mcp.atlas.db import build_reader_engine
from agent_skills_mcp.atlas.index import read_merges
from agent_skills_mcp.atlas.merges import Merges
from agent_skills_mcp.atlas.refs import ConceptRef, DatasetRef, FieldRef, key_of, stored_ref


class ReferenceTerm(BaseModel):
    """A term of the reference, and the other names that count as the same term."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    other_names: tuple[str, ...] = ()


class TermAssignment(BaseModel):
    """A term and the store key of the dataset or field that it is assigned to."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    term: str
    asset: str


class DatasetPair(BaseModel):
    """The store keys of a source dataset and of the dataset that gets data from it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    target: str


class Reference(BaseModel):
    """
    The reference model of a corpus: its terms, the assets that each term is assigned to, the derivations between
    datasets, and each direct pair of datasets that is correct on the way of a derivation.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    terms: tuple[ReferenceTerm, ...]
    term_assignments: tuple[TermAssignment, ...]
    derivations: tuple[DatasetPair, ...]
    steps: tuple[DatasetPair, ...]

    @model_validator(mode="after")
    def assigned_terms_are_terms(self) -> Self:
        names = {term.name for term in self.terms}
        unknown = sorted({assignment.term for assignment in self.term_assignments} - names)
        if unknown:
            raise ValueError(f"term_assignments name terms that terms does not hold: {', '.join(unknown)}")
        return self


@dataclass(frozen=True)
class StoreFacts:
    """
    The claims in force of a store that the score reads, by stored key: each concept with the names that a
    declaration or a name claim gives it, each meaning as its asset and its concept, each derivation as its source
    and its target. The merges resolve each key to its kept element.
    """

    concept_names: Mapping[str, frozenset[str]]
    meanings: frozenset[tuple[str, str]]
    derivations: frozenset[tuple[str, str]]
    merges: Merges


@dataclass(frozen=True)
class Counted:
    """How many of the counted items the score found."""

    found: int
    of: int

    def __str__(self) -> str:
        return f"{self.found} of {self.of}"


@dataclass(frozen=True)
class Measure:
    recall: Counted
    precision: Counted


@dataclass(frozen=True)
class Score:
    terms: Measure
    term_assignments: Measure
    derivations: Measure

    def lines(self) -> list[str]:
        return [
            f"{label}: recall {measure.recall}, precision {measure.precision}"
            for label, measure in (
                ("terms", self.terms),
                ("term assignments", self.term_assignments),
                ("derivations", self.derivations),
            )
        ]


def dataset_of(key: str) -> str:
    """The key of the dataset of a derivation end: a field counts as its dataset."""
    match stored_ref(key):
        case DatasetRef():
            return key
        case FieldRef() as field:
            return key_of(field.container)
        case _:
            raise ValueError(f"a derivation names {key}, which is neither a dataset nor a field")


def reaches(pairs: Iterable[tuple[str, str]], source: str, target: str) -> bool:
    """Whether the pairs form a path of at least one step from the source to the target."""
    following: dict[str, set[str]] = {}
    for start, end in pairs:
        following.setdefault(start, set()).add(end)
    seen: set[str] = set()
    waiting = list(following.get(source, ()))
    while waiting:
        key = waiting.pop()
        if key == target:
            return True
        if key not in seen:
            seen.add(key)
            waiting.extend(following.get(key, ()))
    return False


def score(facts: StoreFacts, reference: Reference) -> Score:
    """The recall and the precision of the terms, the term assignments and the derivations of the facts."""
    kept = facts.merges.kept
    names_of_concept: dict[str, set[str]] = {}
    for concept, names in facts.concept_names.items():
        names_of_concept.setdefault(kept(concept), set()).update(names)
    by_term = {term.name: term for term in reference.terms}

    def matches(concept: str, term: ReferenceTerm) -> bool:
        """A concept in force whose names hold the name or another name of the term, in key form."""
        return concept in names_of_concept and any(
            bare_name_form(name) in names_of_concept[concept] for name in (term.name, *term.other_names)
        )

    matching_concepts = [
        concept for concept in names_of_concept if any(matches(concept, term) for term in reference.terms)
    ]
    found_terms = [term for term in reference.terms if any(matches(concept, term) for concept in names_of_concept)]

    meanings = {(kept(asset), kept(concept)) for asset, concept in facts.meanings}

    def assigned(asset: str, concept: str, assignment: TermAssignment) -> bool:
        return asset == kept(assignment.asset) and matches(concept, by_term[assignment.term])

    found_assignments = [
        assignment
        for assignment in reference.term_assignments
        if any(assigned(asset, concept, assignment) for asset, concept in meanings)
    ]
    matching_meanings = [
        (asset, concept)
        for asset, concept in meanings
        if any(assigned(asset, concept, assignment) for assignment in reference.term_assignments)
    ]

    lifted = {
        (source, target)
        for source, target in (
            (dataset_of(kept(source)), dataset_of(kept(target))) for source, target in facts.derivations
        )
        if source != target
    }
    steps = {(kept(step.source), kept(step.target)) for step in reference.steps}
    found_derivations = [
        derivation
        for derivation in reference.derivations
        if reaches(lifted, kept(derivation.source), kept(derivation.target))
    ]
    return Score(
        terms=Measure(
            recall=Counted(len(found_terms), len(reference.terms)),
            precision=Counted(len(matching_concepts), len(names_of_concept)),
        ),
        term_assignments=Measure(
            recall=Counted(len(found_assignments), len(reference.term_assignments)),
            precision=Counted(len(matching_meanings), len(meanings)),
        ),
        derivations=Measure(
            recall=Counted(len(found_derivations), len(reference.derivations)),
            precision=Counted(len(lifted & steps), len(lifted)),
        ),
    )


def read_facts(connection: Connection) -> StoreFacts:
    """The concepts, meanings and derivations of the claims in force, and the merges of the store."""
    in_force = orm.Claim.state.in_(State.in_force_values)
    concepts = connection.execute(
        select(orm.Thing.key, orm.Thing.name)
        .join(orm.Claim, orm.Claim.id == orm.Thing.claim)
        .where(orm.Thing.kind == "concept", in_force)
    ).all()
    named = connection.execute(
        select(orm.Name.subject, orm.Name.name)
        .join(orm.Claim, orm.Claim.id == orm.Name.claim)
        .where(orm.Name.subject.in_([key for key, _ in concepts]), in_force)
    ).all()
    concept_names: dict[str, set[str]] = {}
    for key, name in concepts:
        match stored_ref(key):
            case ConceptRef(concept=key_name):
                concept_names.setdefault(key, set()).update({key_name, bare_name_form(name)})
            case _:
                raise ValueError(f"the store declares {key} as a concept")
    for subject, name in named:
        concept_names[subject].add(bare_name_form(name))
    meanings = connection.execute(
        select(orm.Meaning.asset, orm.Meaning.concept)
        .join(orm.Claim, orm.Claim.id == orm.Meaning.claim)
        .where(in_force)
    ).all()
    derivations = connection.execute(
        select(orm.Derivation.source, orm.Derivation.target)
        .join(orm.Claim, orm.Claim.id == orm.Derivation.claim)
        .where(in_force)
    ).all()
    return StoreFacts(
        concept_names={key: frozenset(names) for key, names in concept_names.items()},
        meanings=frozenset((asset, concept) for asset, concept in meanings),
        derivations=frozenset((source, target) for source, target in derivations),
        merges=read_merges(connection),
    )


def read_store_facts(store: Path) -> StoreFacts:
    """The facts of the store file, read in one read-only transaction."""
    engine = build_reader_engine(store, frozenset())
    try:
        with engine.begin() as connection:
            return read_facts(connection)
    finally:
        engine.dispose()


def main(arguments: list[str]) -> int:
    match arguments:
        case [store]:
            reference_file = Path(__file__).parent / "atlas_fixture" / "reference.json"
        case [store, reference_text]:
            reference_file = Path(reference_text)
        case _:
            print("usage: python -m tests.atlas_score <store file> [reference file]", file=sys.stderr)
            return 2
    reference = Reference.model_validate_json(reference_file.read_text(encoding="utf-8"))
    print("\n".join(score(read_store_facts(Path(store)), reference).lines()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
