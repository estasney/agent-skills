import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from typing import assert_never

from agent_skills_mcp.atlas.claims import Claim, Passage, Reading, Rejected, Report, Upheld
from agent_skills_mcp.atlas.refs import container_of, key_of, name_of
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
    stale = "stale"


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
        case RuleScope():
            connection.execute(
                "insert into rule_scope values (?, ?, ?, ?, ?)",
                (claim.id, key_of(statement.rule), key_of(statement.scope), statement.status, statement.having_field),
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


def statement_tables() -> tuple[str, ...]:
    return (
        "thing",
        "name",
        "description",
        "derivation",
        "access",
        "meaning",
        "concept_relation",
        "relationship",
        "relationship_field",
        "rule_scope",
        "formula",
        "formula_input",
        "gap",
    )


def refresh_state(connection: sqlite3.Connection, claim_id: str) -> None:
    """Work out the state of one claim again, and move its statement into or out of the statement tables."""
    (record, old, document, revision) = connection.execute(
        "select record, state, document, revision from claim where id = ?", (claim_id,)
    ).fetchone()
    last_read = connection.execute(
        "select revision from reading where document = ? order by recorded desc, rowid desc limit 1", (document,)
    ).fetchone()
    outcomes = sorted(
        outcome
        for (outcome,) in connection.execute("select distinct outcome from verdict where claim = ?", (claim_id,))
    )
    if last_read is not None and last_read[0] != revision:
        new = State.stale
    else:
        match outcomes:
            case []:
                new = State.unverified
            case ["upheld"]:
                new = State.upheld
            case ["rejected"]:
                new = State.rejected
            case _:
                new = State.contested
    excluded = {State.rejected, State.stale, ""}
    if old not in excluded and new in excluded:
        for table in statement_tables():
            connection.execute(f"delete from {table} where claim = ?", (claim_id,))
    if old in excluded and new not in excluded:
        insert_statement(connection, Claim.model_validate_json(record))
    connection.execute("update claim set state = ? where id = ?", (new, claim_id))


def add_claims(connection: sqlite3.Connection, claims: Iterable[Claim]) -> None:
    """A claim whose id is already stored is skipped, because it is the same statement on the same evidence."""
    for claim in claims:
        match claim.evidence:
            case Passage(document=document, revision=revision):
                cited = (document, revision)
            case Report():
                cited = (None, None)
            case _:
                assert_never(claim.evidence)
        added = connection.execute(
            "insert or ignore into claim values (?, ?, '', ?, ?, ?, ?, ?, ?, ?)",
            (
                claim.id,
                claim.statement.kind,
                claim.producer.kind,
                claim.producer.name,
                claim.evidence.kind,
                *cited,
                claim.recorded.isoformat(),
                claim.model_dump_json(),
            ),
        )
        if added.rowcount:
            refresh_state(connection, claim.id)


def add_verdicts(connection: sqlite3.Connection, verdicts: Iterable[Upheld | Rejected]) -> None:
    for verdict in verdicts:
        connection.execute(
            "insert into verdict values (?, ?, ?, ?, ?, ?)",
            (
                verdict.claim,
                verdict.outcome,
                verdict.producer.kind,
                verdict.producer.name,
                verdict.recorded.isoformat(),
                verdict.model_dump_json(),
            ),
        )
        if connection.execute("select 1 from claim where id = ?", (verdict.claim,)).fetchone() is not None:
            refresh_state(connection, verdict.claim)


def add_readings(connection: sqlite3.Connection, readings: Iterable[Reading]) -> None:
    documents: set[str] = set()
    for reading in readings:
        connection.execute(
            "insert into reading values (?, ?, ?, ?, ?)",
            (reading.document, reading.revision, reading.first_line, reading.last_line, reading.recorded.isoformat()),
        )
        documents.add(reading.document)
    for document in sorted(documents):
        for (claim_id,) in connection.execute("select id from claim where document = ?", (document,)).fetchall():
            refresh_state(connection, claim_id)


def create_index(connection: sqlite3.Connection) -> None:
    schema = resources.files("agent_skills_mcp.atlas").joinpath("index_schema.sql").read_text(encoding="utf-8")
    connection.executescript(schema)


def build_index(
    connection: sqlite3.Connection,
    claims: Iterable[Claim],
    verdicts: Iterable[Upheld | Rejected],
    readings: Iterable[Reading] = (),
) -> None:
    """Fill an empty database from the records of an atlas."""
    create_index(connection)
    add_claims(connection, claims)
    add_verdicts(connection, verdicts)
    add_readings(connection, readings)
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
        select rule_in_scope.rule, rule_in_scope.scope, claim.record, claim.state
        from rule_in_scope
        join claim on claim.id = rule_in_scope.claim
        where rule_in_scope.scope in (select value from json_each(?))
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
