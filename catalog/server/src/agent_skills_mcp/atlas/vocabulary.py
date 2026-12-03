from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib import resources
from typing import assert_never

from pydantic import TypeAdapter

from agent_skills_mcp.atlas.files import read_records
from agent_skills_mcp.atlas.names import TermName
from agent_skills_mcp.atlas.records import Kind, Predicate, Statement, Term, TextValue, ThingValue, Trait


def seed_terms() -> list[Kind | Predicate]:
    """The terms that a new atlas starts with."""
    with resources.as_file(resources.files("agent_skills_mcp.atlas") / "seed_terms.jsonl") as path:
        return read_records(path, TypeAdapter[Kind | Predicate](Term))


@dataclass(frozen=True)
class Vocabulary:
    """The kinds and predicates of one atlas. A name can have several definitions until a person or an agent merges them."""

    kinds: Mapping[TermName, tuple[Kind, ...]]
    predicates: Mapping[TermName, tuple[Predicate, ...]]

    @classmethod
    def from_terms(cls, terms: Iterable[Kind | Predicate]) -> "Vocabulary":
        kinds: defaultdict[TermName, list[Kind]] = defaultdict(list)
        predicates: defaultdict[TermName, list[Predicate]] = defaultdict(list)
        for term in terms:
            match term:
                case Kind():
                    if term not in kinds[term.name]:
                        kinds[term.name].append(term)
                case Predicate():
                    if term not in predicates[term.name]:
                        predicates[term.name].append(term)
                case _:
                    assert_never(term)
        return cls(
            kinds={name: tuple(definitions) for name, definitions in kinds.items()},
            predicates={name: tuple(definitions) for name, definitions in predicates.items()},
        )

    def traits_of(self, predicate: TermName) -> frozenset[Trait]:
        """The traits of the first definition, which is the one in effect."""
        definitions = self.predicates.get(predicate, ())
        return frozenset(definitions[0].traits) if definitions else frozenset()

    def term_problems(self) -> list[str]:
        """What a person or an agent must settle in the vocabulary itself."""
        contested = [
            f"{label} '{name}' has {len(definitions)} different definitions"
            for label, terms in (("kind", self.kinds), ("predicate", self.predicates))
            for name, definitions in terms.items()
            if len(definitions) > 1
        ]
        undefined_broader = [
            f"kind '{kind.name}' names the broader kind '{kind.broader}', which is not defined"
            for definitions in self.kinds.values()
            for kind in definitions
            if kind.broader is not None and kind.broader not in self.kinds
        ]
        return contested + undefined_broader

    def statement_problems(self, statement: Statement) -> list[str]:
        """Why the atlas cannot accept the statement. An agent fixes each one or proposes the missing term."""
        undefined_predicates = [
            f"predicate '{name}' is not defined"
            for name in dict.fromkeys((statement.predicate, *(qualifier.name for qualifier in statement.qualifiers)))
            if name not in self.predicates
        ]
        if Trait.classifies not in self.traits_of(statement.predicate):
            return undefined_predicates
        match statement.value:
            case TextValue(text=kind) if kind in self.kinds:
                return undefined_predicates
            case TextValue(text=kind):
                return [*undefined_predicates, f"kind '{kind}' is not defined"]
            case ThingValue():
                return [*undefined_predicates, f"the value of '{statement.predicate}' must be text that names a kind"]
            case _:
                assert_never(statement.value)
