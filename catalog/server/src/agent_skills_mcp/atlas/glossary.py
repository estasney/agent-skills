"""
The checks of categories and of the terms in them that need what the atlas already holds: a parent chain that
returns to its category, and a term in a category of another glossary. Pure: the caller reads the atlas.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    AnyStatement,
    CategoryDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
)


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


def term_glossaries(
    concept: str, statements: Mapping[int, AnyStatement], grounding: GlossaryGrounding
) -> frozenset[str]:
    """
    The glossaries that the concept can be in: those that its glossary statements give, in the atlas and in the
    submission. Without one, the default glossary of the project of each of its declarations.
    """
    stated = grounding.stated_glossaries.get(concept, frozenset()) | {
        key_of(statement.glossary)
        for statement in statements.values()
        if isinstance(statement, ConceptGlossary) and key_of(statement.concept) == concept
    }
    if stated:
        return stated
    declared_here = any(
        isinstance(statement, ConceptDeclaration) and key_of(statement.ref) == concept
        for statement in statements.values()
    )
    here: frozenset[str] = frozenset({grounding.default_glossary}) if declared_here else frozenset()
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
    parents: dict[str, frozenset[str]] = dict(grounding.parents)
    for statement in statements.values():
        if isinstance(statement, CategoryDeclaration) and statement.parent is not None:
            category = key_of(statement.ref)
            parents[category] = parents.get(category, frozenset()) | {key_of(statement.parent)}
    cycles = [
        GlossaryProblem(
            position,
            f"the parent chain of {key_of(statement.ref)} through {key_of(statement.parent)} returns to "
            f"{key_of(statement.ref)}: a category cannot hold itself",
        )
        for position, statement in statements.items()
        if isinstance(statement, CategoryDeclaration)
        and statement.parent is not None
        and returns_to(key_of(statement.ref), key_of(statement.parent), parents)
    ]
    misplaced: list[GlossaryProblem] = []
    for position, statement in statements.items():
        if not isinstance(statement, ConceptCategory):
            continue
        concept, category = key_of(statement.concept), key_of(statement.category)
        glossary = key_of(statement.category.container)
        allowed = term_glossaries(concept, statements, grounding)
        if glossary not in allowed:
            held = ", ".join(sorted(allowed)) or "no glossary"
            misplaced.append(
                GlossaryProblem(
                    position,
                    f"{category} is in {glossary}, and {concept} is in {held}: use a category of the concept's own "
                    "glossary",
                )
            )
    return [*cycles, *misplaced]
