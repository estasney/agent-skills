import argparse
import asyncio
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import assert_never

from pydantic import ConfigDict, Field
from sqlalchemy import Connection, Engine, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, State
from agent_skills_mcp.atlas.db import open_engines
from agent_skills_mcp.atlas.index import find_things, read_found
from agent_skills_mcp.atlas.refs import CodebaseRef, ProcessRef, SystemRef, key_of, stored_ref
from agent_skills_mcp.atlas.render import describe
from agent_skills_mcp.atlas.search import (
    ThingIndex,
    collect_own_texts,
    find_keys,
    find_order,
    find_system,
    list_keywords,
    list_own_names,
    read_statements_about,
    split_name_words,
)
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyStatement,
    Authority,
    ClassificationAssignment,
    ConceptCategory,
    ConceptGlossary,
    ConceptRelation,
    DatasetIndex,
    Declaration,
    Derivation,
    Description,
    ForeignKey,
    Formula,
    Gap,
    KindOfSystem,
    Meaning,
    Name,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PersonRole,
    PrimaryKey,
    Relationship,
    RuleScope,
    RuleStatus,
    SameAs,
    Usage,
)
from agent_skills_mcp.models.base import Model
from agent_skills_mcp.settings import ServerSettings, load_user_settings
from agent_skills_mcp.vexicon_search import build_vexicon_thing_search


@dataclass(frozen=True)
class Candidate:
    """Claim in force and its answer key."""

    claim: str
    kind: str
    statement: str
    expected: str


class Question(Model):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question: str = Field(min_length=1)
    expected: str = Field(min_length=1, description="The key that a search for the question must find.")
    kind: str = Field(min_length=1, description="The statement kind of the claim that the question asks about.")


@dataclass(frozen=True)
class Outcome:
    kind: str
    old: bool
    new: bool


@dataclass(frozen=True)
class Share:
    """Share found per search, per kind or all."""

    kind: str
    questions: int
    old: float
    new: float


def find_expected_key(statement: AnyStatement) -> str | None:
    """Answer key. None for other statements."""
    match statement:
        case Meaning(asset=asset):
            return key_of(asset)
        case Formula(concept=concept):
            return key_of(concept)
        case RuleScope(rule=rule, status=RuleStatus.required):
            return key_of(rule)
        case Relationship(left=left):
            return key_of(left[0].container)
        case Derivation(target=target):
            return key_of(target)
        case (
            RuleScope()
            | Declaration()
            | Name()
            | Description()
            | Access()
            | ConceptRelation()
            | ConceptGlossary()
            | ConceptCategory()
            | Abbreviation()
            | Usage()
            | KindOfSystem()
            | Owner()
            | PersonRole()
            | Authority()
            | PrimaryKey()
            | ForeignKey()
            | DatasetIndex()
            | ClassificationAssignment()
            | Gap()
            | OpenFieldValue()
            | OpenRelation()
            | SameAs()
        ):
            return None
        case _:
            assert_never(statement)


def list_candidates(claims: Iterable[Claim]) -> list[Candidate]:
    return [
        Candidate(claim=claim.id, kind=claim.statement.kind, statement=describe(claim.statement), expected=expected)
        for claim in claims
        if (expected := find_expected_key(claim.statement)) is not None
    ]


def list_key_words(key: str, names: Iterable[str]) -> set[str]:
    """Keywords of key and names."""
    ref = stored_ref(key)
    match ref:
        case ProcessRef(home=SystemRef(system=home) | CodebaseRef(codebase=home)):
            container = [home]
        case _:
            container = [system] if (system := find_system(ref)) is not None else []
    return {
        word
        for name in [*container, *list_own_names(ref), *names]
        for word in list_keywords(" ".join(split_name_words(name)))
    }


def list_refusals(questions: Sequence[Question], names: Mapping[str, Sequence[str]]) -> list[str]:
    """Question must not hold a word of its answer."""
    return [
        f"line {number}: {question.question!r} holds {', '.join(sorted(shared))}, "
        f"a word of {question.expected} or of its names. Ask about the concept, not the name."
        for number, question in enumerate(questions, start=1)
        if (
            shared := set(list_keywords(question.question))
            & list_key_words(question.expected, names.get(question.expected, ()))
        )
    ]


def is_in_top(ranked: Sequence[str], expected: str, top: int) -> bool:
    return expected in ranked[:top]


def compute_shares(outcomes: Sequence[Outcome]) -> list[Share]:
    """All first, then by kind."""

    def compute_share(kind: str, chosen: Sequence[Outcome]) -> Share:
        count = len(chosen)
        return Share(
            kind=kind,
            questions=count,
            old=sum(outcome.old for outcome in chosen) / count if count else 0.0,
            new=sum(outcome.new for outcome in chosen) / count if count else 0.0,
        )

    kinds = sorted({outcome.kind for outcome in outcomes})
    return [
        compute_share("all", outcomes),
        *(compute_share(kind, [outcome for outcome in outcomes if outcome.kind == kind]) for kind in kinds),
    ]


def render_share_lines(found: Sequence[Share], top: int) -> list[str]:
    return [
        f"top {top}: kind | questions | substring search | atlas_find",
        *(f"{share.kind} | {share.questions} | {share.old:.0%} | {share.new:.0%}" for share in found),
    ]


def read_claims_in_force(connection: Connection) -> list[Claim]:
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(orm.Claim.state.in_(State.in_force_values))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    return [found.claim for found in read_found(rows)]


def read_names(connection: Connection, keys: Iterable[str]) -> dict[str, list[str]]:
    about = read_statements_about(connection, sorted(set(keys)))
    return {key: list(collect_own_texts(key, statements).names) for key, statements in about.items()}


async def compute_outcomes(
    reader: Engine, index: ThingIndex | None, questions: Sequence[Question], top: int, limit: int
) -> list[Outcome]:
    def is_found_by_substring(question: Question) -> bool:
        with reader.begin() as connection:
            return is_in_top(find_things(connection, question.question), question.expected, top)

    outcomes: list[Outcome] = []
    for question in questions:
        found = await find_keys(reader, index, question.question, [], limit)
        ranked = [key for key, _ in find_order(found)]
        outcomes.append(
            Outcome(
                kind=question.kind,
                old=await asyncio.to_thread(is_found_by_substring, question),
                new=is_in_top(ranked, question.expected, top),
            )
        )
    return outcomes


async def score_questions(
    reader: Engine, settings: ServerSettings, questions: Sequence[Question], wait: timedelta, top: int
) -> list[str]:
    port = build_vexicon_thing_search(settings, load_user_settings(settings.settings_file))
    index = None if port is None else ThingIndex(port, reader, wait)
    try:
        outcomes = await compute_outcomes(reader, index, questions, top, settings.atlas.listed_matches)
    finally:
        if index is not None:
            await index.aclose()
    note = [] if index is not None else ["Search by meaning is off: atlas_find gave the substring matches only."]
    return [*render_share_lines(compute_shares(outcomes), top), *note]


def score_file(path: Path, wait: timedelta, top: int) -> list[str]:
    questions = [
        Question.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    settings = ServerSettings()
    with open_engines(settings.atlas_path(load_user_settings(settings.settings_file))) as (_, reader):
        with reader.begin() as connection:
            problems = list_refusals(questions, read_names(connection, (question.expected for question in questions)))
        if problems:
            return ["Refused:", *problems]
        return asyncio.run(score_questions(reader, settings, questions, wait, top))


def print_candidates() -> list[str]:
    settings = ServerSettings()
    with (
        open_engines(settings.atlas_path(load_user_settings(settings.settings_file))) as (_, reader),
        reader.begin() as connection,
    ):
        found = list_candidates(read_claims_in_force(connection))
    return [
        json.dumps(
            {"claim": item.claim, "kind": item.kind, "statement": item.statement, "expected": item.expected},
            ensure_ascii=False,
        )
        for item in found
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare the substring search of names with atlas_find.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("candidates", help="print the claims that answer a question, as JSON Lines")
    scoring = commands.add_parser("score", help="score a JSON Lines file of question, expected and kind")
    scoring.add_argument("questions", type=Path)
    scoring.add_argument("--top", type=int, default=5, help="how many results count (default: 5)")
    scoring.add_argument(
        "--wait", type=float, default=600.0, help="seconds to wait for the search index, a first build included"
    )
    arguments = parser.parse_args()
    match arguments.command:
        case "candidates":
            lines = print_candidates()
        case "score":
            lines = score_file(arguments.questions, timedelta(seconds=arguments.wait), arguments.top)
        case _:
            parser.error(f"unknown command {arguments.command}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
