import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from typing import assert_never

from agent_skills_mcp.atlas.claims import Claim, Rejected, Upheld
from agent_skills_mcp.atlas.refs import SystemRef, container_of, key_of, name_of
from agent_skills_mcp.atlas.statements import (
    Access,
    CodebaseDeclaration,
    ConceptDeclaration,
    ConceptRelation,
    DatasetDeclaration,
    Derivation,
    Description,
    FieldDeclaration,
    Formula,
    Gap,
    Meaning,
    Name,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    RuleStatus,
    SystemDeclaration,
)


class State(StrEnum):
    """What the verdicts on a claim add up to."""

    unverified = "unverified"
    upheld = "upheld"
    rejected = "rejected"
    contested = "contested"


@dataclass(frozen=True)
class Found:
    claim: Claim
    state: State


@dataclass(frozen=True)
class RuleInForce:
    """A rule that reaches a thing, with the nearest scopes that decide its status."""

    rule: str
    status: RuleStatus
    decided_by: tuple[Found, ...]


def states_of(claims: Iterable[Claim], verdicts: Iterable[Upheld | Rejected]) -> dict[str, State]:
    outcomes: defaultdict[str, set[str]] = defaultdict(set)
    for verdict in verdicts:
        outcomes[verdict.claim].add(verdict.outcome)

    def state_of(claim: Claim) -> State:
        match sorted(outcomes[claim.id]):
            case []:
                return State.unverified
            case ["upheld"]:
                return State.upheld
            case ["rejected"]:
                return State.rejected
            case _:
                return State.contested

    return {claim.id: state_of(claim) for claim in claims}


def insert_statement(connection: sqlite3.Connection, claim: Claim) -> None:
    statement = claim.statement
    match statement:
        case (
            SystemDeclaration()
            | CodebaseDeclaration()
            | DatasetDeclaration()
            | FieldDeclaration()
            | ProcessDeclaration()
            | ConceptDeclaration()
            | RuleDeclaration()
        ):
            container = container_of(statement.ref)
            connection.execute(
                "insert or ignore into thing values (?, ?, ?, ?, ?)",
                (
                    key_of(statement.ref),
                    statement.ref.kind,
                    None if container is None else key_of(container),
                    name_of(statement.ref),
                    claim.id,
                ),
            )
        case Name():
            connection.execute(
                "insert into name values (?, ?, ?)", (claim.id, key_of(statement.subject), statement.name)
            )
        case Description():
            connection.execute(
                "insert into description values (?, ?, ?)", (claim.id, key_of(statement.subject), statement.text)
            )
        case Derivation():
            connection.execute(
                "insert into derivation values (?, ?, ?, ?, ?, ?, ?)",
                (
                    claim.id,
                    key_of(statement.target),
                    key_of(statement.source),
                    statement.transformation.value,
                    int(statement.transformation.is_direct),
                    None if statement.process is None else key_of(statement.process),
                    statement.expression,
                ),
            )
        case Access():
            connection.execute(
                "insert into access values (?, ?, ?, ?)",
                (claim.id, key_of(statement.process), key_of(statement.asset), statement.mode),
            )
        case Meaning():
            connection.execute(
                "insert into meaning values (?, ?, ?, ?, ?)",
                (claim.id, key_of(statement.asset), key_of(statement.concept), statement.match, statement.restriction),
            )
        case ConceptRelation():
            connection.execute(
                "insert into concept_relation values (?, ?, ?, ?)",
                (claim.id, key_of(statement.subject), statement.relation, key_of(statement.other)),
            )
        case Relationship():
            connection.execute(
                "insert into relationship values (?, ?, ?, ?)",
                (
                    claim.id,
                    key_of(statement.left[0].container),
                    key_of(statement.right[0].container),
                    statement.cardinality,
                ),
            )
            connection.executemany(
                "insert into relationship_field values (?, ?, ?, ?)",
                [
                    (claim.id, position, key_of(left), key_of(right))
                    for position, (left, right) in enumerate(zip(statement.left, statement.right, strict=True))
                ],
            )
        case RuleScope(scope=SystemRef() as system, having_field=str() as field_name):
            connection.execute(
                """
                insert into rule_scope
                select distinct :claim, :rule, dataset.key, :status
                from thing as dataset
                join thing as field on field.container = dataset.key and field.kind = 'field'
                where dataset.container = :system and lower(field.name) = lower(:field_name)
                """,
                {
                    "claim": claim.id,
                    "rule": key_of(statement.rule),
                    "status": statement.status,
                    "system": key_of(system),
                    "field_name": field_name,
                },
            )
        case RuleScope():
            connection.execute(
                "insert into rule_scope values (?, ?, ?, ?)",
                (claim.id, key_of(statement.rule), key_of(statement.scope), statement.status),
            )
        case Formula():
            connection.execute(
                "insert into formula values (?, ?, ?)", (claim.id, key_of(statement.concept), statement.expression)
            )
            connection.executemany(
                "insert into formula_input values (?, ?)", [(claim.id, key_of(field)) for field in statement.inputs]
            )
        case Gap():
            connection.execute(
                "insert into gap values (?, ?, ?, ?, ?)",
                (claim.id, key_of(statement.subject), statement.missing, statement.cause, statement.detail),
            )
        case _:
            assert_never(statement)


def build_index(connection: sqlite3.Connection, claims: Sequence[Claim], verdicts: Sequence[Upheld | Rejected]) -> None:
    """Fill an empty database from the records of an atlas."""
    schema = resources.files("agent_skills_mcp.atlas").joinpath("index_schema.sql").read_text(encoding="utf-8")
    connection.executescript(schema)
    states = states_of(claims, verdicts)
    distinct = list({claim.id: claim for claim in claims}.values())
    connection.executemany(
        "insert into claim values (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                claim.id,
                claim.statement.kind,
                states[claim.id],
                claim.producer.kind,
                claim.producer.name,
                claim.evidence.kind,
                claim.recorded.isoformat(),
                claim.model_dump_json(),
            )
            for claim in distinct
        ],
    )
    connection.executemany(
        "insert into verdict values (?, ?, ?, ?, ?, ?)",
        [
            (
                verdict.claim,
                verdict.outcome,
                verdict.producer.kind,
                verdict.producer.name,
                verdict.recorded.isoformat(),
                verdict.model_dump_json(),
            )
            for verdict in verdicts
        ],
    )
    accepted = [claim for claim in distinct if states[claim.id] is not State.rejected]

    def is_scope_by_field_name(claim: Claim) -> bool:
        match claim.statement:
            case RuleScope(having_field=str()):
                return True
            case _:
                return False

    # A scope by field name reads the declared fields, so it is stored after every other statement.
    for claim in sorted(accepted, key=is_scope_by_field_name):
        insert_statement(connection, claim)
    connection.commit()


def read_found(rows: Iterable[tuple[str, str]]) -> list[Found]:
    return [Found(claim=Claim.model_validate_json(record), state=State(state)) for record, state in rows]


def upstream_of(connection: sqlite3.Connection, keys: Iterable[str]) -> list[Found]:
    """
    Every derivation on a path from the things to where their data comes from.

    A field also follows the derivations of its dataset, because what filters or joins a dataset shapes each field.
    """
    rows = connection.execute(
        """
        with recursive reached (key) as (
            select value from json_each(:keys)
            union
            select thing.container from reached join thing on thing.key = reached.key where thing.kind = 'field'
            union
            select derivation.source from reached join derivation on derivation.target = reached.key
        )
        select claim.record, claim.state
        from reached
        join derivation on derivation.target = reached.key
        join claim on claim.id = derivation.claim
        order by claim.recorded, claim.id
        """,
        {"keys": json.dumps(list(keys))},
    ).fetchall()
    return read_found(rows)


def downstream_of(connection: sqlite3.Connection, keys: Iterable[str]) -> list[Found]:
    """Every derivation on a path from the things to what is derived from them. A dataset includes its fields."""
    rows = connection.execute(
        """
        with recursive reached (key) as (
            select value from json_each(:keys)
            union
            select thing.key from reached join thing on thing.container = reached.key where thing.kind = 'field'
            union
            select derivation.target from reached join derivation on derivation.source = reached.key
        )
        select claim.record, claim.state
        from reached
        join derivation on derivation.source = reached.key
        join claim on claim.id = derivation.claim
        order by claim.recorded, claim.id
        """,
        {"keys": json.dumps(list(keys))},
    ).fetchall()
    return read_found(rows)


def rules_in_force(connection: sqlite3.Connection, key: str) -> list[RuleInForce]:
    """
    The rules that reach a thing from itself, its containers and everything its data comes from.

    A scope on a thing or on one of its containers decides for that thing, and the nearest one wins. Only where
    none exists do the sources of the thing and of its containers decide. A rule is required if it is required
    on any path, because one input that arrives unfiltered is enough.
    """
    steps = connection.execute(
        """
        with recursive reached (key) as (
            select :key
            union
            select thing.container from reached join thing on thing.key = reached.key where thing.container is not null
            union
            select derivation.source from reached join derivation on derivation.target = reached.key
        )
        select 'container', reached.key, thing.container
        from reached join thing on thing.key = reached.key where thing.container is not null
        union
        select 'source', reached.key, derivation.source
        from reached join derivation on derivation.target = reached.key
        """,
        {"key": key},
    ).fetchall()
    containers = {inner: outer for step, inner, outer in steps if step == "container"}
    sources: defaultdict[str, list[str]] = defaultdict(list)
    for step, target, source in steps:
        if step == "source":
            sources[target].append(source)
    reached = {key, *(nearer for _, nearer, _ in steps), *(farther for _, _, farther in steps)}
    scopes: defaultdict[str, defaultdict[str, list[Found]]] = defaultdict(lambda: defaultdict(list))
    for rule, scope, record, state in connection.execute(
        """
        select rule_scope.rule, rule_scope.scope, claim.record, claim.state
        from rule_scope
        join claim on claim.id = rule_scope.claim
        where rule_scope.scope in (select value from json_each(?))
        order by claim.recorded, claim.id
        """,
        (json.dumps(sorted(reached)),),
    ):
        scopes[rule][scope].append(Found(claim=Claim.model_validate_json(record), state=State(state)))

    def with_containers(thing: str) -> list[str]:
        chain = [thing]
        while chain[-1] in containers:
            chain.append(containers[chain[-1]])
        return chain

    def nearest_scopes(by_scope: dict[str, list[Found]]) -> list[Found]:
        nearest: list[Found] = []
        seen = {key}
        pending = [key]
        while pending:
            chain = with_containers(pending.pop())
            deciding = next((thing for thing in chain if thing in by_scope), None)
            if deciding is not None:
                nearest.extend(found for found in by_scope[deciding] if found not in nearest)
                continue
            unseen = list(dict.fromkeys(source for thing in chain for source in sources[thing] if source not in seen))
            seen.update(unseen)
            pending.extend(unseen)
        return nearest

    def status_of(found: Found) -> RuleStatus:
        match found.claim.statement:
            case RuleScope(status=status):
                return status
            case other:
                raise TypeError(f"expected a rule scope, got {other.kind}")

    in_force: list[RuleInForce] = []
    for rule, by_scope in sorted(scopes.items()):
        nearest = nearest_scopes(by_scope)
        required = any(status_of(found) is RuleStatus.required for found in nearest)
        in_force.append(
            RuleInForce(
                rule=rule, status=RuleStatus.required if required else RuleStatus.holds, decided_by=tuple(nearest)
            )
        )
    return in_force


def find_things(connection: sqlite3.Connection, text: str) -> list[str]:
    """The keys of things whose own name, or a name that a claim gives them, holds the text. Letter case is ignored."""
    rows = connection.execute(
        """
        select key from thing where instr(lower(name), lower(:text)) > 0
        union
        select subject from name where instr(lower(name), lower(:text)) > 0
        order by 1
        """,
        {"text": text},
    ).fetchall()
    return [key for (key,) in rows]
