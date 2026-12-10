"""
The checks of categories and of the terms in them that need what the atlas already holds: a parent chain that
returns to its category, and a term in a category of another glossary. Pure: the caller reads the atlas.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import assert_never

from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyStatement,
    Authority,
    CategoryDeclaration,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    DatasetDeclaration,
    DatasetIndex,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Formula,
    Gap,
    GlossaryDeclaration,
    KindOfSystem,
    Meaning,
    Name,
    NamespaceDeclaration,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PartDeclaration,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    RuleDeclaration,
    RuleScope,
    SameAs,
    SystemDeclaration,
    Usage,
)
from agent_skills_mcp.atlas.statements import Relationship as Join


@dataclass(frozen=True)
class GlossaryGrounding:
    """What the atlas holds of glossaries and categories, for the checks of one submission."""

    parents: Mapping[str, frozenset[str]]
    """By category key, the parents that its declarations in force give."""
    stated_glossaries: Mapping[str, frozenset[str]]
    """By concept key, the glossaries that its glossary statements in force give."""
    home_glossaries: Mapping[str, frozenset[str]]
    """By concept key, the default glossaries of the projects of its declarations in force."""
    default_glossary: str
    """The default glossary of the project of the submission."""


@dataclass(frozen=True)
class GlossaryProblem:
    position: int
    text: str


@dataclass(frozen=True)
class Parented:
    """A category declaration with a parent, at its position in the submission."""

    position: int
    category: str
    parent: str


@dataclass(frozen=True)
class Filed:
    """A concept category statement, at its position in the submission."""

    position: int
    concept: str
    category: str
    glossary: str


@dataclass
class SubmittedGlossaryFacts:
    """What one submission says of glossaries, categories and the terms in them."""

    parented: list[Parented] = field(default_factory=list)
    filed: list[Filed] = field(default_factory=list)
    stated_glossaries: defaultdict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    declared_concepts: set[str] = field(default_factory=set)


def submitted_glossary_facts(statements: Mapping[int, AnyStatement]) -> SubmittedGlossaryFacts:
    facts = SubmittedGlossaryFacts()
    for position, statement in statements.items():
        match statement:
            case CategoryDeclaration(ref=ref, parent=parent) if parent is not None:
                facts.parented.append(Parented(position, key_of(ref), key_of(parent)))
            case ConceptCategory(concept=concept, category=category):
                facts.filed.append(Filed(position, key_of(concept), key_of(category), key_of(category.container)))
            case ConceptGlossary(concept=concept, glossary=glossary):
                facts.stated_glossaries[key_of(concept)].add(key_of(glossary))
            case ConceptDeclaration(ref=ref):
                facts.declared_concepts.add(key_of(ref))
            case (
                CategoryDeclaration()
                | SystemDeclaration()
                | CodebaseDeclaration()
                | NamespaceDeclaration()
                | DatasetDeclaration()
                | FieldDeclaration()
                | ProcessDeclaration()
                | RuleDeclaration()
                | GlossaryDeclaration()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | Abbreviation()
                | Usage()
                | ClassificationDeclaration()
                | KindOfSystem()
                | Owner()
                | PersonDeclaration()
                | PartDeclaration()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Join()
                | RuleScope()
                | Formula()
                | Gap()
                | OpenDeclaration()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
            ):
                pass
            case _:
                assert_never(statement)
    return facts


def term_glossaries(concept: str, facts: SubmittedGlossaryFacts, grounding: GlossaryGrounding) -> frozenset[str]:
    """
    The glossaries that the concept can be in: those that its glossary statements give, in the atlas and in the
    submission. Without one, the default glossary of the project of each of its declarations.
    """
    stated = grounding.stated_glossaries.get(concept, frozenset()) | facts.stated_glossaries.get(concept, set())
    if stated:
        return frozenset(stated)
    here: set[str] = {grounding.default_glossary} if concept in facts.declared_concepts else set()
    return grounding.home_glossaries.get(concept, frozenset()) | here


def returns_to(category: str, start: str, parents: Mapping[str, frozenset[str]]) -> bool:
    """The parent chain from `start` reaches `category`."""
    seen: set[str] = set()
    pending = [start]
    while pending:
        current = pending.pop()
        if current == category:
            return True
        if current not in seen:
            seen.add(current)
            pending.extend(parents.get(current, ()))
    return False


def glossary_problems(statements: Mapping[int, AnyStatement], grounding: GlossaryGrounding) -> list[GlossaryProblem]:
    """A parent chain that returns to its category, and a term in a category of a glossary that is not its own."""
    facts = submitted_glossary_facts(statements)
    parents: dict[str, frozenset[str]] = dict(grounding.parents)
    for item in facts.parented:
        parents[item.category] = parents.get(item.category, frozenset()) | {item.parent}
    cycles = [
        GlossaryProblem(
            item.position,
            f"the parent chain of {item.category} through {item.parent} returns to {item.category}: a category "
            "cannot hold itself",
        )
        for item in facts.parented
        if returns_to(item.category, item.parent, parents)
    ]
    misplaced: list[GlossaryProblem] = []
    for item in facts.filed:
        allowed = term_glossaries(item.concept, facts, grounding)
        if item.glossary not in allowed:
            held = ", ".join(sorted(allowed)) or "no glossary"
            misplaced.append(
                GlossaryProblem(
                    item.position,
                    f"{item.category} is in {item.glossary}, and {item.concept} is in {held}: use a category of the "
                    "concept's own glossary",
                )
            )
    return [*cycles, *misplaced]
