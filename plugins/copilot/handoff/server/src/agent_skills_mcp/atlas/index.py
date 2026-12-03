"""
The derived index of an atlas: the claim states, and the queries that tools and the build answer from it. Every
function runs on a connection that the caller owns, inside the caller's transaction.

The functions come in four blocks: the claim states and the writes, the rules in force, the lookups, and SQL
from an agent. The types of all four come first.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum, nonmember

from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    SQLColumnExpression,
    func,
    insert,
    or_,
    select,
    text,
    union,
    union_all,
    update,
)

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Reading, Rejected, Upheld
from agent_skills_mcp.atlas.queries.lineage import downstream_select, rule_scopes_select, rule_walk, upstream_select
from agent_skills_mcp.atlas.queries.writes import claim_insert, statement_deletes, statement_inserts, utc_text
from agent_skills_mcp.atlas.refs import Ref, key_of
from agent_skills_mcp.atlas.statements import (
    AccessMode,
    RuleScope,
    RuleStatus,
    Transformation,
    declared_by,
    mentioned_by,
)
from agent_skills_mcp.atlas.submission import RuleExpression

type SqlValue = int | float | str | bytes | None
type SqlParameter = str | int | float | bool | None


class State(StrEnum):
    """What the verdicts on a claim add up to."""

    unverified = "unverified"
    upheld = "upheld"
    rejected = "rejected"
    contested = "contested"
    stale = "stale"

    in_force_values = nonmember(frozenset({unverified, upheld, contested}))
    """
    The values of the states in force, for SQL. A claim in force holds its statement in the statement tables. A
    rejected or stale claim does not.
    """

    @property
    def in_force(self) -> bool:
        return self in State.in_force_values


@dataclass(frozen=True)
class Found:
    claim: Claim
    state: State


@dataclass(frozen=True)
class RuleInForce:
    """
    A rule that reaches a thing, with the nearest scopes that decide its status. `own` is true if those scopes are
    on the thing or on one of its containers, and false if the rule reaches the thing through its sources.
    """

    rule: str
    status: RuleStatus
    decided_by: tuple[Found, ...]
    own: bool


@dataclass(frozen=True)
class RuleGraph:
    """
    What the walk from the thing `key` reached. `containers` maps each reached thing to its container, and
    `sources` each reached target to the sources of its derivations. `scopes` holds, for each rule, the claims of
    its scopes by the thing in scope.
    """

    key: str
    containers: Mapping[str, str]
    sources: Mapping[str, Sequence[str]]
    scopes: Mapping[str, Mapping[str, Sequence[Found]]]


@dataclass(frozen=True)
class RuleInScope:
    """
    A rule in force for a thing. `expression` is None if no declaration in force gives the rule one. `own` is as in
    `RuleInForce`.
    """

    rule: str
    status: RuleStatus
    expression: str | None
    own: bool


@dataclass(frozen=True)
class Window:
    """Numbered lines of one document at one revision."""

    document: str
    revision: str
    first_line: int
    last_line: int


@dataclass(frozen=True)
class SeenDocument:
    """A document that the atlas saw, with the revision of its latest reading."""

    document: str
    revision: str


@dataclass(frozen=True)
class Contained:
    key: str
    data_types: tuple[str, ...]


@dataclass(frozen=True)
class DescribedField:
    key: str
    data_types: tuple[str, ...]
    names: tuple[str, ...]
    descriptions: tuple[str, ...]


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
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[SqlValue, ...], ...]
    truncated: bool


def latest_reading(document: str) -> Select[int, str]:
    """The id and revision of the document's latest reading."""
    return (
        select(orm.Reading.id, orm.Reading.revision)
        .where(orm.Reading.document == document)
        .order_by(orm.Reading.recorded.desc(), orm.Reading.id.desc())
        .limit(1)
    )


def stale(connection: Connection, claim_id: str, document: str | None, revision: str | None) -> bool:
    """
    The latest reading of the cited document has another revision and does not keep the claim. A claim with a
    report cites no document, so it is never stale.
    """
    if document is None:
        return False
    latest = connection.execute(latest_reading(document)).one_or_none()
    if latest is None or latest.revision == revision:
        return False
    kept = select(orm.Kept.claim).where(orm.Kept.reading == latest.id, orm.Kept.claim == claim_id)
    return connection.scalar(kept) is None


def restore_declaration(connection: Connection, declared: Ref, leaving: str) -> None:
    """A thing stays declared while another claim that declares it is neither rejected nor stale."""
    other = connection.scalar(
        select(orm.Claim.record)
        .select_from(orm.Mention)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(
            orm.Mention.key == key_of(declared),
            orm.Claim.kind == declared.kind,
            orm.Claim.id != leaving,
            orm.Claim.state.in_(State.in_force_values),
        )
        .order_by(orm.Claim.recorded, orm.Claim.id)
        .limit(1)
    )
    if other is not None:
        for statement in statement_inserts(Claim.model_validate_json(other)):
            connection.execute(statement)


def refresh_state(connection: Connection, claim_id: str) -> None:
    """
    Work out the state of one claim again, and move its statement into or out of the statement tables. A rejected
    claim stays rejected when its document changes, so a decision is never lost to a new revision.
    """
    record, old, document, revision = connection.execute(
        select(orm.Claim.record, orm.Claim.state, orm.Claim.document, orm.Claim.revision).where(
            orm.Claim.id == claim_id
        )
    ).one()
    # A person's latest verdict decides, so that a person resolves a contested claim.
    decided = connection.scalar(
        select(orm.Verdict.outcome)
        .where(orm.Verdict.claim == claim_id, orm.Verdict.producer_kind == "person")
        .order_by(orm.Verdict.recorded.desc(), orm.Verdict.id.desc())
        .limit(1)
    )
    outcomes = (
        [decided]
        if decided is not None
        else sorted(connection.scalars(select(orm.Verdict.outcome).distinct().where(orm.Verdict.claim == claim_id)))
    )
    match outcomes:
        case ["rejected"]:
            new = State.rejected
        case _ if stale(connection, claim_id, document, revision):
            new = State.stale
        case []:
            new = State.unverified
        case ["upheld"]:
            new = State.upheld
        case _:
            new = State.contested
    # A claim that was just added has no state yet.
    was_in_force = old is not None and State(old).in_force
    if was_in_force and not new.in_force:
        for statement in statement_deletes(claim_id):
            connection.execute(statement)
        declared = declared_by(Claim.model_validate_json(record).statement)
        if declared is not None:
            restore_declaration(connection, declared, claim_id)
    if new.in_force and not was_in_force:
        for statement in statement_inserts(Claim.model_validate_json(record)):
            connection.execute(statement)
    connection.execute(update(orm.Claim).where(orm.Claim.id == claim_id).values(state=new))


def subjects_of(claim: Claim) -> list[str]:
    """The keys of the things a claim is about. A declaration is about the thing it declares, not its container."""
    declared = declared_by(claim.statement)
    refs = mentioned_by(claim.statement) if declared is None else (declared,)
    return list(dict.fromkeys(key_of(ref) for ref in refs))


def add_claims(connection: Connection, claims: Iterable[Claim]) -> None:
    """A claim whose id is already stored is skipped, because it is the same statement on the same evidence."""
    for claim in claims:
        if connection.execute(claim_insert(claim)).rowcount:
            connection.execute(insert(orm.Mention), [{"claim": claim.id, "key": key} for key in subjects_of(claim)])
            refresh_state(connection, claim.id)


def add_verdicts(connection: Connection, verdicts: Iterable[Upheld | Rejected]) -> None:
    for verdict in verdicts:
        connection.execute(
            insert(orm.Verdict).values(
                claim=verdict.claim,
                outcome=verdict.outcome,
                producer_kind=verdict.producer.kind,
                producer_name=verdict.producer.name,
                recorded=utc_text(verdict.recorded),
                record=verdict.model_dump_json(),
            )
        )
        if connection.scalar(select(orm.Claim.id).where(orm.Claim.id == verdict.claim)) is not None:
            refresh_state(connection, verdict.claim)


def add_readings(connection: Connection, readings: Iterable[Reading]) -> None:
    """
    Each claim of a document that was read again gets its state again, so a claim that the reading does not keep
    goes stale at once.
    """
    documents: set[str] = set()
    for reading in readings:
        reading_id = connection.execute(
            insert(orm.Reading)
            .values(document=reading.document, revision=reading.revision, recorded=utc_text(reading.recorded))
            .returning(orm.Reading.id)
        ).scalar_one()
        if reading.kept:
            connection.execute(insert(orm.Kept), [{"reading": reading_id, "claim": claim} for claim in reading.kept])
        documents.add(reading.document)
    for document in sorted(documents):
        for claim_id in connection.scalars(select(orm.Claim.id).where(orm.Claim.document == document)).all():
            refresh_state(connection, claim_id)


def build_index(
    connection: Connection,
    claims: Iterable[Claim],
    verdicts: Iterable[Upheld | Rejected],
    readings: Iterable[Reading] = (),
) -> None:
    """Add records of an atlas to the index. Claims come first, so that verdicts and readings find them."""
    add_claims(connection, claims)
    add_verdicts(connection, verdicts)
    add_readings(connection, readings)


def container_chain(thing: str, containers: Mapping[str, str]) -> list[str]:
    """The thing, its container, the container of that, and so on."""
    chain = [thing]
    while chain[-1] in containers:
        chain.append(containers[chain[-1]])
    return chain


def nearest_scopes(graph: RuleGraph, by_scope: Mapping[str, Sequence[Found]]) -> list[Found]:
    """
    The scopes of one rule that decide for `graph.key`. On each path from the thing through its sources, the first
    thing whose container chain holds a scope decides, and the nearest container in that chain wins.
    """
    nearest: list[Found] = []
    seen = {graph.key}
    pending = [graph.key]
    while pending:
        chain = container_chain(pending.pop(), graph.containers)
        deciding = next((thing for thing in chain if thing in by_scope), None)
        if deciding is not None:
            nearest.extend(found for found in by_scope[deciding] if found not in nearest)
            continue
        unseen = list(
            dict.fromkeys(source for thing in chain for source in graph.sources.get(thing, ()) if source not in seen)
        )
        seen.update(unseen)
        pending.extend(unseen)
    return nearest


def scope_status(found: Found) -> RuleStatus:
    match found.claim.statement:
        case RuleScope(status=status):
            return status
        case other:
            raise TypeError(f"expected a rule scope, got {other.kind}")


def rules_reaching(graph: RuleGraph) -> list[RuleInForce]:
    """
    The rules that reach `graph.key` from itself, its containers and everything its data comes from, ordered by
    rule.

    A scope on a thing or on one of its containers decides for that thing, and the nearest one wins. Only where
    none exists do the sources of the thing and of its containers decide. A rule is required if it is required
    on any path, because one input that arrives unfiltered is enough.
    """
    own_chain = container_chain(graph.key, graph.containers)
    in_force: list[RuleInForce] = []
    for rule, by_scope in sorted(graph.scopes.items()):
        nearest = nearest_scopes(graph, by_scope)
        required = any(scope_status(found) is RuleStatus.required for found in nearest)
        in_force.append(
            RuleInForce(
                rule=rule,
                status=RuleStatus.required if required else RuleStatus.holds,
                decided_by=tuple(nearest),
                own=any(thing in by_scope for thing in own_chain),
            )
        )
    return in_force


def rules_in_force(connection: Connection, key: str, ignored_document: str | None = None) -> list[RuleInForce]:
    """
    The rules in force for a thing, as `rules_reaching` works them out from the walk that the index holds.
    Derivations and scopes whose claims cite `ignored_document` do not count.
    """
    walk = rule_walk(key, ignored_document)
    containers = {inner: outer for inner, outer in connection.execute(walk.containers) if outer is not None}
    sources: defaultdict[str, list[str]] = defaultdict(list)
    for target, source in connection.execute(walk.sources):
        sources[target].append(source)
    reached = {
        key,
        *containers,
        *containers.values(),
        *sources,
        *(source for found in sources.values() for source in found),
    }
    scopes: defaultdict[str, defaultdict[str, list[Found]]] = defaultdict(lambda: defaultdict(list))
    for rule, scope, record, state in connection.execute(rule_scopes_select(sorted(reached), ignored_document)):
        scopes[rule][scope].append(Found(claim=Claim.model_validate_json(record), state=State(state)))
    return rules_reaching(RuleGraph(key=key, containers=containers, sources=sources, scopes=scopes))


def rules_in_scope(connection: Connection, key: str, ignored_document: str | None = None) -> list[RuleInScope]:
    """The rules in force for a thing, as `rules_in_force` finds them, each with the expression of its declaration."""
    in_force = rules_in_force(connection, key, ignored_document)
    expressions = dict(
        connection.execute(
            select(orm.Thing.key, func.json_extract(orm.Claim.record, "$.statement.expression"))
            .join(orm.Claim, orm.Claim.id == orm.Thing.claim)
            .where(orm.Thing.key.in_([rule.rule for rule in in_force]))
        ).all()
    )
    return [
        RuleInScope(rule=rule.rule, status=rule.status, expression=expressions.get(rule.rule), own=rule.own)
        for rule in in_force
    ]


def required_rules(connection: Connection, dataset_key: str) -> list[RuleExpression]:
    """
    The rules that a scope on the dataset or on one of its containers requires, so that a derivation from the
    dataset must state what it did with them. A rule that reaches the dataset only through its sources is left
    out: the derivation that brought it there already stated it, and it keeps reaching what derives from the dataset.
    """
    return [
        RuleExpression(rule=rule.rule, expression=rule.expression)
        for rule in rules_in_scope(connection, dataset_key)
        if rule.status is RuleStatus.required and rule.own
    ]


def read_found(rows: Iterable[tuple[str, str | None]]) -> list[Found]:
    return [Found(claim=Claim.model_validate_json(record), state=State(state)) for record, state in rows]


def latest_revision(connection: Connection, document: str) -> str | None:
    """The revision of the document's latest reading. None for a document that the atlas never saw."""
    row = connection.execute(latest_reading(document)).one_or_none()
    return None if row is None else row.revision


def upstream_of(connection: Connection, keys: Iterable[str]) -> list[Found]:
    """
    Every derivation on a path from the things to where their data comes from.

    A field also follows the derivations of its dataset, because what filters or joins a dataset shapes each field.
    """
    return read_found(connection.execute(upstream_select(list(keys))))


def downstream_of(connection: Connection, keys: Iterable[str]) -> list[Found]:
    """Every derivation on a path from the things to what is derived from them. A dataset includes its fields."""
    return read_found(connection.execute(downstream_select(list(keys))))


def words_of(text: str) -> list[str]:
    """Letters, digits and underscores, in lower case, as an identifier or a word is spelled."""
    return re.findall(r"\w+", text.casefold())


def things_named_in(connection: Connection, text: str, limit: int) -> NamedInText:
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
    names = union_all(
        select(orm.Thing.key, orm.Thing.kind, orm.Thing.container, orm.Thing.name),
        select(orm.Thing.key, orm.Thing.kind, orm.Thing.container, orm.Name.name)
        .select_from(orm.Name)
        .join(orm.Thing, orm.Thing.key == orm.Name.subject),
    )
    for key, kind, container, name in connection.execute(names):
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


def processes_and_rules_declared_by(connection: Connection, claim_ids: Iterable[str]) -> list[str]:
    """The keys of the processes and rules that the claims declare, unless a claim is rejected."""
    return list(
        connection.scalars(
            select(orm.Mention.key)
            .distinct()
            .select_from(orm.Claim)
            .join(orm.Mention, orm.Mention.claim == orm.Claim.id)
            .where(
                orm.Claim.id.in_(sorted(claim_ids)),
                orm.Claim.kind.in_(("process", "rule")),
                orm.Claim.state != State.rejected,
            )
            .order_by(orm.Mention.key)
        )
    )


def documents_below(connection: Connection, home_key: str) -> list[SeenDocument]:
    """
    The documents of one system or codebase that the atlas saw, ordered by name, each with the revision of its
    latest reading. The name of such a document is the key of its home, `/`, and the file's path.
    """
    prefix = f"{home_key}/"
    newest = (
        func.row_number()
        .over(partition_by=orm.Reading.document, order_by=(orm.Reading.recorded.desc(), orm.Reading.id.desc()))
        .label("newest")
    )
    # substr and not like: like ignores letter case and reads '%' and '_' in a key as patterns.
    readings = (
        select(orm.Reading.document, orm.Reading.revision, newest)
        .where(func.substr(orm.Reading.document, 1, len(prefix)) == prefix)
        .subquery()
    )
    rows = connection.execute(
        select(readings.c.document, readings.c.revision).where(readings.c.newest == 1).order_by(readings.c.document)
    )
    return [SeenDocument(document=document, revision=revision) for document, revision in rows]


def find_things(connection: Connection, text: str) -> list[str]:
    """
    The keys of things whose own name, a name that a claim gives them, or a description of them holds the text.
    Letter case is ignored, and a space, an underscore and a hyphen count as the same character, since names
    join their words with any of them.
    """

    def joined_with_spaces(value: SQLColumnExpression[str] | str) -> ColumnElement[str]:
        return func.replace(func.replace(func.lower(value), "_", " "), "-", " ")

    def holds_text(column: SQLColumnExpression[str]) -> ColumnElement[bool]:
        return func.instr(joined_with_spaces(column), joined_with_spaces(text)) > 0

    found = union(
        select(orm.Thing.key.label("key")).where(holds_text(orm.Thing.name)),
        select(orm.Name.subject).where(holds_text(orm.Name.name)),
        select(orm.Description.subject).where(holds_text(orm.Description.text)),
    ).subquery()
    return list(connection.scalars(select(found.c.key).order_by(found.c.key)))


def contents_of(connection: Connection, key: str) -> list[Contained]:
    """
    The things that one thing contains, ordered by key: the datasets and processes of a system, the fields of a
    dataset. Each carries the data types that declarations in force give it.
    """
    rows = connection.execute(
        select(orm.Thing.key, func.json_extract(orm.Claim.record, "$.statement.data_type"))
        .select_from(orm.Thing)
        .outerjoin(orm.Mention, orm.Mention.key == orm.Thing.key)
        .outerjoin(
            orm.Claim,
            (orm.Claim.id == orm.Mention.claim)
            & (orm.Claim.kind == orm.Thing.kind)
            & orm.Claim.state.in_(State.in_force_values),
        )
        .where(orm.Thing.container == key)
        .order_by(orm.Thing.key, orm.Claim.recorded, orm.Claim.id)
    )
    data_types: defaultdict[str, list[str]] = defaultdict(list)
    for contained, data_type in rows:
        data_types[contained].extend(() if data_type is None else (data_type,))
    return [Contained(key=contained, data_types=tuple(dict.fromkeys(types))) for contained, types in data_types.items()]


def declared_keys(connection: Connection) -> frozenset[str]:
    """The keys of things declared by a claim that is neither rejected nor stale."""
    return frozenset(connection.scalars(select(orm.Thing.key)))


def held_claim_ids(connection: Connection, claim_ids: Iterable[str]) -> frozenset[str]:
    """The ids among `claim_ids` of the claims that the index holds, in any state."""
    return frozenset(connection.scalars(select(orm.Claim.id).where(orm.Claim.id.in_(sorted(claim_ids)))))


def claims_with_ids(connection: Connection, claim_ids: Iterable[str]) -> dict[str, Found]:
    """The claims among `claim_ids` that the index holds, in every state, by id."""
    rows = connection.execute(select(orm.Claim.record, orm.Claim.state).where(orm.Claim.id.in_(sorted(set(claim_ids)))))
    return {found.claim.id: found for found in read_found(rows)}


def relationships_of_fields(connection: Connection, dataset_key: str) -> list[Found]:
    """The relationships, in every state, that pair a field of the dataset with a field of a dataset."""
    rows = connection.execute(
        select(orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.kind == "relationship",
            orm.Claim.id.in_(
                select(orm.Mention.claim)
                .join(orm.Thing, orm.Thing.key == orm.Mention.key)
                .where(orm.Thing.container == dataset_key, orm.Thing.kind == "field")
            ),
        )
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    return read_found(rows)


def claims_about(connection: Connection, key: str) -> list[Found]:
    """Every claim about one thing, in every state."""
    rows = connection.execute(
        select(orm.Claim.record, orm.Claim.state)
        .select_from(orm.Mention)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(orm.Mention.key == key)
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    return read_found(rows)


def claims_citing(connection: Connection, window: Window) -> list[Found]:
    """The claims whose passage cites lines inside the window, in every state."""
    rows = connection.execute(
        select(orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.document == window.document,
            orm.Claim.revision == window.revision,
            orm.Claim.first_line >= window.first_line,
            orm.Claim.last_line <= window.last_line,
        )
        .order_by(orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )
    return read_found(rows)


def claims_of_document(connection: Connection, document: str) -> list[Found]:
    """Every claim whose passage cites the document, at any revision and in every state."""
    rows = connection.execute(
        select(orm.Claim.record, orm.Claim.state)
        .where(orm.Claim.document == document)
        .order_by(orm.Claim.revision, orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )
    return read_found(rows)


def kept_claims(connection: Connection, document: str) -> list[Found]:
    """The claims that the latest reading of the document keeps, in every state."""
    latest = latest_reading(document).subquery()
    rows = connection.execute(
        select(orm.Claim.record, orm.Claim.state)
        .select_from(orm.Kept)
        .join(latest, latest.c.id == orm.Kept.reading)
        .join(orm.Claim, orm.Claim.id == orm.Kept.claim)
        .order_by(orm.Claim.revision, orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )
    return read_found(rows)


def unverified_by_models(connection: Connection) -> list[Claim]:
    """
    The unverified passage claims of agents and people. The caller finds the units that hold them. A script's
    claims are exact, so no model reviews them.
    """
    rows = connection.scalars(
        select(orm.Claim.record)
        .where(
            orm.Claim.state == State.unverified,
            orm.Claim.evidence_kind == "passage",
            orm.Claim.producer_kind != "script",
        )
        .order_by(orm.Claim.document, orm.Claim.revision, orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )
    return [Claim.model_validate_json(record) for record in rows]


def dataset_keys(connection: Connection, system_key: str) -> list[str]:
    return list(
        connection.scalars(
            select(orm.Thing.key)
            .where(orm.Thing.container == system_key, orm.Thing.kind == "dataset")
            .order_by(orm.Thing.key)
        )
    )


def describe_dataset(connection: Connection, key: str) -> DescribedDataset:
    """
    The dataset's names and descriptions, the processes that write it or its fields, the derivations of the whole
    dataset, the rules in force for it, and each field with its types, names and descriptions, ordered by key.

    Claims that cite the rendering of this dataset are left out. Otherwise each extraction from the rendering
    would change its text, and so its revision, and the claims of the extraction would become stale.
    """
    declared = select(orm.Thing.key).where(orm.Thing.key == key, orm.Thing.kind == "dataset")
    if connection.scalar(declared) is None:
        raise LookupError(f"{key} is not a declared dataset")
    not_from_rendering = orm.Claim.document.is_distinct_from(key)
    fields_of_dataset = select(orm.Thing.key).where(orm.Thing.container == key)
    declarations = connection.execute(
        select(orm.Thing.key, func.json_extract(orm.Claim.record, "$.statement.data_type"))
        .select_from(orm.Thing)
        .join(orm.Mention, orm.Mention.key == orm.Thing.key)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(
            orm.Thing.container == key,
            orm.Thing.kind == "field",
            orm.Claim.kind == "field",
            orm.Claim.state.in_(State.in_force_values),
            not_from_rendering,
        )
        .order_by(orm.Thing.key, orm.Claim.recorded, orm.Claim.id)
    )
    data_types: defaultdict[str, list[str]] = defaultdict(list)
    for field, data_type in declarations:
        data_types[field].extend(() if data_type is None else (data_type,))
    names: defaultdict[str, list[str]] = defaultdict(list)
    for subject, name in connection.execute(
        select(orm.Name.subject, orm.Name.name)
        .join(orm.Claim, orm.Claim.id == orm.Name.claim)
        .where(not_from_rendering, or_(orm.Name.subject == key, orm.Name.subject.in_(fields_of_dataset)))
        .order_by(orm.Name.subject, orm.Name.name)
    ):
        names[subject].append(name)
    descriptions: defaultdict[str, list[str]] = defaultdict(list)
    for subject, description in connection.execute(
        select(orm.Description.subject, orm.Description.text)
        .join(orm.Claim, orm.Claim.id == orm.Description.claim)
        .where(
            not_from_rendering,
            or_(orm.Description.subject == key, orm.Description.subject.in_(fields_of_dataset)),
        )
        .order_by(orm.Description.subject, orm.Description.text)
    ):
        descriptions[subject].append(description)
    writers = connection.scalars(
        select(orm.Access.process)
        .distinct()
        .join(orm.Claim, orm.Claim.id == orm.Access.claim)
        .where(
            orm.Access.mode == AccessMode.write,
            not_from_rendering,
            or_(orm.Access.asset == key, orm.Access.asset.in_(fields_of_dataset)),
        )
        .order_by(orm.Access.process)
    ).all()
    sources = connection.execute(
        select(orm.Derivation.source, orm.Derivation.transformation, orm.Derivation.expression)
        .distinct()
        .join(orm.Claim, orm.Claim.id == orm.Derivation.claim)
        .where(orm.Derivation.target == key, not_from_rendering)
        .order_by(orm.Derivation.source, orm.Derivation.transformation, orm.Derivation.expression)
    )
    return DescribedDataset(
        key=key,
        names=tuple(dict.fromkeys(names[key])),
        descriptions=tuple(dict.fromkeys(descriptions[key])),
        writers=tuple(writers),
        sources=tuple(
            DatasetSource(source=source, transformation=Transformation(transformation), expression=expression)
            for source, transformation, expression in sources
        ),
        rules=tuple(rules_in_scope(connection, key, ignored_document=key)),
        fields=tuple(
            DescribedField(
                key=field,
                data_types=tuple(dict.fromkeys(types)),
                names=tuple(dict.fromkeys(names[field])),
                descriptions=tuple(dict.fromkeys(descriptions[field])),
            )
            for field, types in data_types.items()
        ),
    )


def deciding_people(connection: Connection, claim_ids: Iterable[str]) -> dict[str, str]:
    """
    The name of the person whose verdict decided the state of each claim, by claim id. A person's latest verdict
    decides, and only while the claim's state is its outcome: a claim that went stale since is not decided by it.
    """
    latest = (
        func.row_number()
        .over(partition_by=orm.Verdict.claim, order_by=(orm.Verdict.recorded.desc(), orm.Verdict.id.desc()))
        .label("latest")
    )
    verdicts = (
        select(orm.Verdict.claim, orm.Verdict.outcome, orm.Verdict.producer_name, latest)
        .where(orm.Verdict.producer_kind == "person", orm.Verdict.claim.in_(sorted(claim_ids)))
        .subquery()
    )
    decided = (
        select(verdicts.c.claim, verdicts.c.producer_name)
        .join(orm.Claim, orm.Claim.id == verdicts.c.claim)
        .where(verdicts.c.latest == 1, orm.Claim.state == verdicts.c.outcome)
    )
    return dict(connection.execute(decided).all())


def claim_counts(connection: Connection) -> dict[State, int]:
    """The number of claims in each state, with every state present."""
    counted = dict(connection.execute(select(orm.Claim.state, func.count()).group_by(orm.Claim.state)).all())
    return {state: counted.get(state.value, 0) for state in State}


def query_read_only(
    connection: Connection, sql: str, parameters: Mapping[str, SqlParameter], row_limit: int
) -> QueryResult:
    """
    One SQL statement from an agent, on a connection of the reader engine. The statement holds no quoted text: it
    names each value as `:name`, and `parameters` holds the values, which reach the database only as bound
    parameters. A single quote, a name without a value, or a value that the statement does not name raises
    `ValueError` with one line per problem. The reader engine reads a double-quoted word only as a name. The
    database refuses a statement other than a read of the index with `sqlalchemy.exc.DatabaseError`. Rows after
    `row_limit` are not read.
    """
    help_line = (
        "Put each value in parameters and name it in the statement as :name, as in "
        '`select kind from thing where key = :key` with parameters {"key": "dataset:shop/crm/customer"}.'
    )
    if "'" in sql:
        # A colon inside quoted text would count as a name, so the names are checked only without quotes.
        raise ValueError(
            f"The statement holds a single quote. It holds no quoted text, not even in a comment.\n{help_line}"
        )
    statement = text(sql)
    named = set(statement.compile().params)
    without_value = sorted(named - parameters.keys())
    problems = [
        *(f"The statement names :{name}, and parameters holds no value for it." for name in without_value),
        *(
            f"parameters holds {name!r}, which the statement does not name as :{name}. Remove it, or name it."
            for name in sorted(parameters.keys() - named)
        ),
        *([help_line] if without_value else []),
    ]
    if problems:
        raise ValueError("\n".join(problems))
    result = connection.execute(statement, parameters)
    if not result.returns_rows:
        return QueryResult(columns=(), rows=(), truncated=False)
    try:
        rows = result.fetchmany(row_limit + 1)
        columns = tuple(result.keys())
    finally:
        # An unread result keeps its statement, and so its read transaction, open.
        result.close()
    return QueryResult(
        columns=columns, rows=tuple(tuple(row) for row in rows[:row_limit]), truncated=len(rows) > row_limit
    )


def index_tables() -> list[orm.TableDescription]:
    """The tables and the view that SQL from an agent reads, with the comments of the tables and columns."""
    return orm.describe_tables([*orm.derived_tables(), orm.rule_in_scope])
