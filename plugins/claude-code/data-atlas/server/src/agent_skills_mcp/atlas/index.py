import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from importlib import resources
from typing import assert_never

from agent_skills_mcp.atlas.claims import Claim, Passage, Reading, Rejected, Report, Upheld
from agent_skills_mcp.atlas.refs import Ref, container_of, key_of, name_of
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
    Transformation,
    declared_by,
    mentioned_by,
)
from agent_skills_mcp.atlas.submission import RequiredRule

type SqlValue = int | float | str | bytes | None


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


@dataclass(frozen=True)
class Window:
    """Numbered lines of one document at one revision."""

    document: str
    revision: str
    first_line: int
    last_line: int


@dataclass(frozen=True)
class DescribedField:
    key: str
    data_types: tuple[str, ...]
    names: tuple[str, ...]
    descriptions: tuple[str, ...]


@dataclass(frozen=True)
class RuleInScope:
    """A rule in force for a thing. `expression` is None if no declaration in force gives the rule one."""

    rule: str
    status: RuleStatus
    expression: str | None


@dataclass(frozen=True)
class DatasetSource:
    """A derivation of a whole dataset: a source that supplies its rows or decides which rows it holds."""

    source: str
    transformation: Transformation
    expression: str | None


@dataclass(frozen=True)
class DescribedDataset:
    """What the atlas knows of a dataset and its fields from every source except the rendering of the dataset itself."""

    key: str
    names: tuple[str, ...]
    descriptions: tuple[str, ...]
    writers: tuple[str, ...]
    sources: tuple[DatasetSource, ...]
    rules: tuple[RuleInScope, ...]
    fields: tuple[DescribedField, ...]


@dataclass(frozen=True)
class SeenDocument:
    """A document that the atlas saw, with the revision of its latest reading."""

    document: str
    revision: str


@dataclass(frozen=True)
class NamedDataset:
    """A dataset named in a text, with its fields named there and the rules in force for it."""

    key: str
    fields: tuple[str, ...]
    rules: tuple[RuleInScope, ...]


@dataclass(frozen=True)
class NamedInText:
    """
    The declared things that a text names. `things` holds the systems, codebases, concepts, rules and processes.
    `left_out` counts the keys that the limit cut.
    """

    things: tuple[str, ...]
    datasets: tuple[NamedDataset, ...]
    left_out: int


@dataclass(frozen=True)
class Contained:
    key: str
    data_types: tuple[str, ...]


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[SqlValue, ...], ...]
    truncated: bool


@dataclass(frozen=True)
class TableColumns:
    table: str
    columns: tuple[str, ...]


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
                "insert into gap values (?, ?, ?, ?)",
                (claim.id, key_of(statement.subject), statement.missing, statement.cause),
            )
        case _:
            assert_never(statement)


def utc_text(moment: datetime) -> str:
    """Times in one zone and with every digit compare as text in the order of time, so the index sorts them."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def latest_revision(connection: sqlite3.Connection, document: str) -> str | None:
    """The revision of the document's latest reading. None for a document that the atlas never saw."""
    row = connection.execute(
        "select revision from reading where document = ? order by recorded desc, rowid desc limit 1", (document,)
    ).fetchone()
    return None if row is None else row[0]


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
    read_revision = None if document is None else latest_revision(connection, document)
    # A person's latest verdict decides, so that a person resolves a contested claim.
    decided = connection.execute(
        "select outcome from verdict where claim = ? and producer_kind = 'person'"
        " order by recorded desc, rowid desc limit 1",
        (claim_id,),
    ).fetchone()
    outcomes = (
        [decided[0]]
        if decided is not None
        else sorted(
            outcome
            for (outcome,) in connection.execute("select distinct outcome from verdict where claim = ?", (claim_id,))
        )
    )
    if read_revision is not None and read_revision != revision:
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
        declared = declared_by(Claim.model_validate_json(record).statement)
        if declared is not None:
            restore_declaration(connection, declared, claim_id)
    if old in excluded and new not in excluded:
        insert_statement(connection, Claim.model_validate_json(record))
    connection.execute("update claim set state = ? where id = ?", (new, claim_id))


def restore_declaration(connection: sqlite3.Connection, declared: Ref, leaving: str) -> None:
    """A thing stays declared while another claim that declares it is neither rejected nor stale."""
    other = connection.execute(
        """
        select claim.record
        from mention join claim on claim.id = mention.claim
        where mention.key = ? and claim.kind = ? and claim.id != ? and claim.state in ('unverified', 'upheld', 'contested')
        order by claim.recorded, claim.id
        limit 1
        """,
        (key_of(declared), declared.kind, leaving),
    ).fetchone()
    if other is not None:
        insert_statement(connection, Claim.model_validate_json(other[0]))


def subjects_of(claim: Claim) -> list[str]:
    """The keys of the things a claim is about. A declaration is about the thing it declares, not its container."""
    declared = declared_by(claim.statement)
    refs = mentioned_by(claim.statement) if declared is None else (declared,)
    return list(dict.fromkeys(key_of(ref) for ref in refs))


def add_claims(connection: sqlite3.Connection, claims: Iterable[Claim]) -> None:
    """A claim whose id is already stored is skipped, because it is the same statement on the same evidence."""
    for claim in claims:
        match claim.evidence:
            case Passage(document=document, revision=revision, first_line=first_line, last_line=last_line):
                cited = (document, revision, first_line, last_line)
            case Report():
                cited = (None, None, None, None)
            case _:
                assert_never(claim.evidence)
        added = connection.execute(
            """
            insert or ignore into claim (
                id, kind, state, producer_kind, producer_name, evidence_kind,
                document, revision, first_line, last_line, recorded, record
            )
            values (?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                claim.id,
                claim.statement.kind,
                claim.producer.kind,
                claim.producer.name,
                claim.evidence.kind,
                *cited,
                utc_text(claim.recorded),
                claim.model_dump_json(),
            ),
        )
        if added.rowcount:
            connection.executemany("insert into mention values (?, ?)", [(claim.id, key) for key in subjects_of(claim)])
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
                utc_text(verdict.recorded),
                verdict.model_dump_json(),
            ),
        )
        if connection.execute("select 1 from claim where id = ?", (verdict.claim,)).fetchone() is not None:
            refresh_state(connection, verdict.claim)


def add_readings(connection: sqlite3.Connection, readings: Iterable[Reading]) -> None:
    """Each claim of a document that was read again gets its state again, so old claims go stale at once."""
    documents: set[str] = set()
    for reading in readings:
        connection.execute(
            "insert into reading values (?, ?, ?)", (reading.document, reading.revision, utc_text(reading.recorded))
        )
        documents.add(reading.document)
    for document in sorted(documents):
        for (claim_id,) in connection.execute("select id from claim where document = ?", (document,)).fetchall():
            refresh_state(connection, claim_id)


def index_schema() -> tuple[str, int]:
    """The schema script and its version, a hash of the script. A changed script makes an older index outdated."""
    schema = resources.files("agent_skills_mcp.atlas").joinpath("index_schema.sql").read_text(encoding="utf-8")
    return schema, int.from_bytes(hashlib.sha256(schema.encode()).digest()[:4]) >> 1


def create_index(connection: sqlite3.Connection) -> None:
    schema, version = index_schema()
    connection.executescript(schema)
    connection.execute(f"pragma user_version = {version}")


def index_is_current(connection: sqlite3.Connection) -> bool:
    """False for an empty database too, whose version is 0."""
    (version,) = connection.execute("pragma user_version").fetchone()
    return version == index_schema()[1]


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


def rules_in_force(connection: sqlite3.Connection, key: str, ignored_document: str | None = None) -> list[RuleInForce]:
    """
    The rules that reach a thing from itself, its containers and everything its data comes from.

    A scope on a thing or on one of its containers decides for that thing, and the nearest one wins. Only where
    none exists do the sources of the thing and of its containers decide. A rule is required if it is required
    on any path, because one input that arrives unfiltered is enough.

    Derivations and scopes whose claims cite `ignored_document` do not count.
    """
    steps = connection.execute(
        """
        with recursive counted (target, source) as (
            select derivation.target, derivation.source
            from derivation join claim on claim.id = derivation.claim
            where :ignored is null or claim.document is not :ignored
        ),
        reached (key) as (
            select :key
            union
            select thing.container from reached join thing on thing.key = reached.key where thing.container is not null
            union
            select counted.source from reached join counted on counted.target = reached.key
        )
        select 'container', reached.key, thing.container
        from reached join thing on thing.key = reached.key where thing.container is not null
        union
        select 'source', reached.key, counted.source
        from reached join counted on counted.target = reached.key
        """,
        {"key": key, "ignored": ignored_document},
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
        where rule_in_scope.scope in (select value from json_each(:reached))
            and (:ignored is null or claim.document is not :ignored)
        order by claim.recorded, claim.id
        """,
        {"reached": json.dumps(sorted(reached)), "ignored": ignored_document},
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


def rules_in_scope(connection: sqlite3.Connection, key: str, ignored_document: str | None = None) -> list[RuleInScope]:
    """The rules in force for a thing, as `rules_in_force` finds them, each with the expression of its declaration."""
    in_force = rules_in_force(connection, key, ignored_document)
    expressions = dict(
        connection.execute(
            """
            select thing.key, json_extract(claim.record, '$.statement.expression')
            from thing join claim on claim.id = thing.claim
            where thing.key in (select value from json_each(?))
            """,
            (json.dumps([rule.rule for rule in in_force]),),
        ).fetchall()
    )
    return [RuleInScope(rule=rule.rule, status=rule.status, expression=expressions.get(rule.rule)) for rule in in_force]


def required_rules(connection: sqlite3.Connection, dataset_key: str) -> list[RequiredRule]:
    """The rules that a reader of the dataset must apply, so that a derivation from it must state what it did."""
    return [
        RequiredRule(rule=rule.rule, expression=rule.expression)
        for rule in rules_in_scope(connection, dataset_key)
        if rule.status is RuleStatus.required
    ]


def words_of(text: str) -> list[str]:
    """Letters, digits and underscores, in lower case, as an identifier or a word is spelled."""
    return re.findall(r"\w+", text.casefold())


def things_named_in(connection: sqlite3.Connection, text: str, limit: int) -> NamedInText:
    """
    The declared things whose last name, or a name that a claim gives them, occurs in the text as whole words.
    Letter case is ignored, and any run of other characters separates two words of a name.

    A field is listed only under its dataset, and only if the text names the dataset too. Field names such as
    `id`, `name` or `status` are the short common words of a catalog, and would otherwise match almost any text.

    The listed keys, fields included, are at most `limit`: first the other things, then each dataset with its
    fields, each group ordered by key.
    """
    text_words = words_of(text)
    present = set(text_words)
    padded = f" {' '.join(text_words)} "
    named: dict[str, tuple[str, str | None]] = {}
    for key, kind, container, name in connection.execute(
        """
        select key, kind, container, name from thing
        union all
        select thing.key, thing.kind, thing.container, name.name from name join thing on thing.key = name.subject
        """
    ):
        name_words = words_of(name)
        if key not in named and name_words and name_words[0] in present and f" {' '.join(name_words)} " in padded:
            named[key] = (kind, container)
    fields: defaultdict[str, list[str]] = defaultdict(list)
    for key, (kind, container) in sorted(named.items()):
        if kind == "field" and container in named:
            fields[container].append(key)
    things = [key for key, (kind, _) in sorted(named.items()) if kind not in {"dataset", "field"}]
    shown_things = things[:limit]
    room = limit - len(shown_things)
    datasets: list[NamedDataset] = []
    for key in sorted(key for key, (kind, _) in named.items() if kind == "dataset"):
        if room == 0:
            break
        shown_fields = fields[key][: room - 1]
        room -= 1 + len(shown_fields)
        datasets.append(NamedDataset(key=key, fields=tuple(shown_fields), rules=tuple(rules_in_scope(connection, key))))
    total = len(things) + sum(1 + len(fields[key]) for key, (kind, _) in named.items() if kind == "dataset")
    shown = len(shown_things) + sum(1 + len(dataset.fields) for dataset in datasets)
    return NamedInText(things=tuple(shown_things), datasets=tuple(datasets), left_out=total - shown)


def processes_and_rules_declared_in(connection: sqlite3.Connection, window: Window) -> list[str]:
    """The keys of the processes and rules that claims citing lines inside the window declare, unless rejected."""
    rows = connection.execute(
        """
        select distinct mention.key
        from claim join mention on mention.claim = claim.id
        where claim.document = ? and claim.revision = ? and claim.first_line >= ? and claim.last_line <= ?
            and claim.kind in ('process', 'rule') and claim.state != 'rejected'
        order by mention.key
        """,
        (window.document, window.revision, window.first_line, window.last_line),
    ).fetchall()
    return [key for (key,) in rows]


def documents_below(connection: sqlite3.Connection, home_key: str) -> list[SeenDocument]:
    """
    The documents of one system or codebase that the atlas saw, ordered by name, each with the revision of its
    latest reading. The name of such a document is the key of its home, `/`, and the file's path.
    """
    rows = connection.execute(
        """
        select document, revision
        from (
            select document, revision,
                row_number() over (partition by document order by recorded desc, rowid desc) as newest
            from reading
            where substr(document, 1, length(:prefix)) = :prefix
        )
        where newest = 1
        order by document
        """,
        {"prefix": f"{home_key}/"},
    ).fetchall()
    return [SeenDocument(document=document, revision=revision) for document, revision in rows]


def find_things(connection: sqlite3.Connection, text: str) -> list[str]:
    """
    The keys of things whose own name, a name that a claim gives them, or a description of them holds the text.
    Letter case is ignored.
    """
    rows = connection.execute(
        """
        select key from thing where instr(lower(name), lower(:text)) > 0
        union
        select subject from name where instr(lower(name), lower(:text)) > 0
        union
        select subject from description where instr(lower(text), lower(:text)) > 0
        order by 1
        """,
        {"text": text},
    ).fetchall()
    return [key for (key,) in rows]


def contents_of(connection: sqlite3.Connection, key: str) -> list[Contained]:
    """
    The things that one thing contains, ordered by key: the datasets and processes of a system, the fields of a
    dataset. Each carries the data types that declarations in force give it.
    """
    rows = connection.execute(
        """
        select thing.key, json_extract(claim.record, '$.statement.data_type')
        from thing
        left join mention on mention.key = thing.key
        left join claim on claim.id = mention.claim and claim.kind = thing.kind
            and claim.state in ('unverified', 'upheld', 'contested')
        where thing.container = ?
        order by thing.key, claim.recorded, claim.id
        """,
        (key,),
    ).fetchall()
    data_types: defaultdict[str, list[str]] = defaultdict(list)
    for contained, data_type in rows:
        data_types[contained].extend(() if data_type is None else (data_type,))
    return [Contained(key=contained, data_types=tuple(dict.fromkeys(types))) for contained, types in data_types.items()]


def declared_keys(connection: sqlite3.Connection) -> frozenset[str]:
    """The keys of things declared by a claim that is neither rejected nor stale."""
    return frozenset(key for (key,) in connection.execute("select key from thing"))


def claims_about(connection: sqlite3.Connection, key: str) -> list[Found]:
    """Every claim about one thing, in every state."""
    rows = connection.execute(
        """
        select claim.record, claim.state
        from mention join claim on claim.id = mention.claim
        where mention.key = ?
        order by claim.recorded, claim.id
        """,
        (key,),
    ).fetchall()
    return read_found(rows)


def claims_citing(connection: sqlite3.Connection, window: Window) -> list[Found]:
    """The claims whose passage cites lines inside the window, in every state."""
    rows = connection.execute(
        """
        select record, state
        from claim
        where document = ? and revision = ? and first_line >= ? and last_line <= ?
        order by first_line, last_line, id
        """,
        (window.document, window.revision, window.first_line, window.last_line),
    ).fetchall()
    return read_found(rows)


def cited_by_unverified(connection: sqlite3.Connection) -> list[Window]:
    """
    The lines that unverified claims of agents and people cite as passages. The caller finds the units that
    hold them. A script's claims are exact, so no model reviews them.
    """
    rows = connection.execute(
        """
        select distinct document, revision, first_line, last_line
        from claim
        where state = 'unverified' and evidence_kind = 'passage' and producer_kind != 'script'
        order by document, revision, first_line, last_line
        """
    ).fetchall()
    return [
        Window(document=document, revision=revision, first_line=first_line, last_line=last_line)
        for document, revision, first_line, last_line in rows
    ]


def dataset_keys(connection: sqlite3.Connection, system_key: str) -> list[str]:
    rows = connection.execute(
        "select key from thing where container = ? and kind = 'dataset' order by key", (system_key,)
    ).fetchall()
    return [key for (key,) in rows]


def describe_dataset(connection: sqlite3.Connection, key: str) -> DescribedDataset:
    """
    The dataset's names and descriptions, the processes that write it or its fields, the derivations of the whole
    dataset, the rules in force for it, and each field with its types, names and descriptions, ordered by key.

    Claims that cite the rendering of this dataset are left out. Otherwise each extraction from the rendering
    would change its text, and so its revision, and the claims of the extraction would become stale.
    """
    if connection.execute("select 1 from thing where key = ? and kind = 'dataset'", (key,)).fetchone() is None:
        raise LookupError(f"{key} is not a declared dataset")
    declarations = connection.execute(
        """
        select thing.key, json_extract(claim.record, '$.statement.data_type')
        from thing
        join mention on mention.key = thing.key
        join claim on claim.id = mention.claim
        where thing.container = :dataset and thing.kind = 'field' and claim.kind = 'field'
            and claim.state in ('unverified', 'upheld', 'contested') and claim.document is not :dataset
        order by thing.key, claim.recorded, claim.id
        """,
        {"dataset": key},
    ).fetchall()
    data_types: defaultdict[str, list[str]] = defaultdict(list)
    for field, data_type in declarations:
        data_types[field].extend(() if data_type is None else (data_type,))
    labels: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    for label, subject, text in connection.execute(
        """
        select 'name', name.subject, name.name
        from name join claim on claim.id = name.claim
        where claim.document is not :dataset
            and (name.subject = :dataset or name.subject in (select key from thing where container = :dataset))
        union all
        select 'description', description.subject, description.text
        from description join claim on claim.id = description.claim
        where claim.document is not :dataset
            and (description.subject = :dataset or description.subject in (select key from thing where container = :dataset))
        order by 2, 1, 3
        """,
        {"dataset": key},
    ):
        labels[(label, subject)].append(text)

    def unique(texts: list[str]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(texts))

    writers = connection.execute(
        """
        select distinct access.process
        from access join claim on claim.id = access.claim
        where access.mode = 'write' and claim.document is not :dataset
            and (access.asset = :dataset or access.asset in (select key from thing where container = :dataset))
        order by 1
        """,
        {"dataset": key},
    ).fetchall()
    sources = connection.execute(
        """
        select distinct derivation.source, derivation.transformation, derivation.expression
        from derivation join claim on claim.id = derivation.claim
        where derivation.target = :dataset and claim.document is not :dataset
        order by 1, 2, 3
        """,
        {"dataset": key},
    ).fetchall()
    return DescribedDataset(
        key=key,
        names=unique(labels[("name", key)]),
        descriptions=unique(labels[("description", key)]),
        writers=tuple(process for (process,) in writers),
        sources=tuple(
            DatasetSource(source=source, transformation=Transformation(transformation), expression=expression)
            for source, transformation, expression in sources
        ),
        rules=tuple(rules_in_scope(connection, key, ignored_document=key)),
        fields=tuple(
            DescribedField(
                key=field,
                data_types=unique(types),
                names=unique(labels[("name", field)]),
                descriptions=unique(labels[("description", field)]),
            )
            for field, types in data_types.items()
        ),
    )


def claim_counts(connection: sqlite3.Connection) -> dict[State, int]:
    """The number of claims in each state, with every state present."""
    counted = dict(connection.execute("select state, count(*) from claim group by state").fetchall())
    return {state: counted.get(state.value, 0) for state in State}


def query_read_only(connection: sqlite3.Connection, sql: str, row_limit: int) -> QueryResult:
    """
    One SQL statement from an agent. SQLite refuses every action except reading, so a write fails inside the
    database with `sqlite3.DatabaseError`. Rows after `row_limit` are not read.
    """
    reading = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

    def authorize(action: int, *details: str | None) -> int:
        return sqlite3.SQLITE_OK if action in reading else sqlite3.SQLITE_DENY

    connection.set_authorizer(authorize)
    try:
        cursor = connection.execute(sql)
    finally:
        connection.set_authorizer(None)
    try:
        rows = cursor.fetchmany(row_limit + 1)
        columns = tuple(column[0] for column in cursor.description or ())
    finally:
        # An unfinished statement keeps its read lock, which would block the next sync.
        cursor.close()
    return QueryResult(
        columns=columns, rows=tuple(tuple(row) for row in rows[:row_limit]), truncated=len(rows) > row_limit
    )


def index_tables(connection: sqlite3.Connection) -> list[TableColumns]:
    """The tables and views of the index with their columns."""
    tables = connection.execute(
        "select name from sqlite_schema where type in ('table', 'view') and name not like 'sqlite_%' order by name"
    ).fetchall()
    return [
        TableColumns(
            table=table,
            columns=tuple(
                column for (column,) in connection.execute("select name from pragma_table_info(?)", (table,))
            ),
        )
        for (table,) in tables
    ]
