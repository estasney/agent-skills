from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Annotated

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import Agent, Claim, Person, Report, Script, stated_by_a_person
from agent_skills_mcp.atlas.glossary import GlossaryGrounding, glossary_problems
from agent_skills_mcp.atlas.parts import HeldPart, shared_prefix_problems
from agent_skills_mcp.atlas.refs import key_of, known_kind_hint, stored_ref
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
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
    Description,
    FieldDeclaration,
    ForeignKey,
    GlossaryDeclaration,
    KindOfSystem,
    Name,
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
    declared_by,
    undeclared,
    undeclared_home_words,
)

type ControlledStatement = Annotated[
    SystemDeclaration
    | CodebaseDeclaration
    | PartDeclaration
    | DatasetDeclaration
    | FieldDeclaration
    | ProcessDeclaration
    | ConceptDeclaration
    | RuleDeclaration
    | GlossaryDeclaration
    | CategoryDeclaration
    | ClassificationDeclaration
    | PersonDeclaration
    | Name
    | Description
    | ConceptRelation
    | ConceptGlossary
    | ConceptCategory
    | Abbreviation
    | Usage
    | KindOfSystem
    | Owner
    | PersonRole
    | Authority
    | PrimaryKey
    | ForeignKey
    | DatasetIndex
    | ClassificationAssignment
    | RuleScope
    | OpenDeclaration
    | OpenFieldValue
    | OpenRelation
    | SameAs,
    Field(discriminator="kind"),
]


def hint_of(key: str) -> str:
    """The clause that names a known kind close to the kind of an undeclared open element, after `; `."""
    hint = known_kind_hint(stored_ref(key))
    return "" if hint is None else f"; {hint}"


def undeclared_words(statement: ControlledStatement, key: str) -> str:
    """The problem of a statement that names `key`, a thing that is not declared."""
    home = undeclared_home_words(statement, key)
    return f"{key} is not declared: add its declaration to the statements" if home is None else home


def accept_declarations(
    statements: Mapping[int, ControlledStatement],
    report: Report,
    declared: AbstractSet[str],
    glossaries: GlossaryGrounding,
    parts: Mapping[str, Sequence[HeldPart]],
    producer: Script | Agent | Person,
    recorded: AwareDatetime,
) -> Accepted | Refused:
    """
    Accept each direct statement, by its position, that has no problem. Refuse a statement that names a thing that
    is not declared, and then each statement that names a thing that only a refused statement declares. Only the
    user states an authority: an agent's own is refused. A part takes no prefix that another part of its codebase holds: `parts`, by the
    key of each codebase, its parts in force. Refused when no statement is accepted.
    """
    claims = {
        position: Claim.record(statement, report, producer, recorded) for position, statement in statements.items()
    }
    problems: defaultdict[int, list[str]] = defaultdict(list)
    for problem in glossary_problems(dict(statements), glossaries):
        problems[problem.position].append(problem.text)
    for position, text in shared_prefix_problems(dict(statements), parts):
        problems[position].append(text)
    for position, claim in claims.items():
        if isinstance(claim.statement, Authority) and not stated_by_a_person(claim):
            problems[position].append("only the user states an authority: record the user's words with the origin user")
    while True:
        kept = {position: statement for position, statement in statements.items() if position not in problems}
        declarers: defaultdict[str, list[int]] = defaultdict(list)
        for position, statement in statements.items():
            if position in problems and (ref := declared_by(statement)) is not None:
                declarers[key_of(ref)].append(position)
        known = declared | {key_of(ref) for statement in kept.values() if (ref := declared_by(statement)) is not None}
        more = {
            position: [
                f"{key} is declared only by the refused {', '.join(f'statements.{other}' for other in declarers[key])}"
                if key in declarers
                else f"{undeclared_words(statement, key)}{hint_of(key)}"
                for key in missing
            ]
            for position, statement in kept.items()
            if (missing := undeclared([statement], known))
        }
        if not more:
            break
        problems.update(more)
    lines = tuple(f"statements.{position}: {text}" for position in sorted(problems) for text in problems[position])
    accepted = tuple(claim for position, claim in claims.items() if position not in problems)
    if not accepted:
        return Refused(lines)
    return Accepted(accepted, lines)


def declared_codebases(statements: Iterable[ControlledStatement]) -> list[str]:
    return [key_of(statement.ref) for statement in statements if isinstance(statement, CodebaseDeclaration)]
