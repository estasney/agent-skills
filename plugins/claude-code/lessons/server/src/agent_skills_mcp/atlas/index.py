import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime
from itertools import batched
from typing import assert_never

from sqlalchemy import (
    ColumnElement,
    Connection,
    Select,
    SQLColumnExpression,
    delete,
    func,
    insert,
    or_,
    select,
    text,
    union,
    union_all,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.agent_sql import QueryResult, SqlParameter, TableDescription
from agent_skills_mcp.atlas.base import ClaimId, known_or_other
from agent_skills_mcp.atlas.claims import (
    Claim,
    Found,
    Reading,
    Rejected,
    Script,
    State,
    StoredVerdict,
    UnrecognizedClaim,
    Upheld,
    basis_of,
    stored_claim,
    stored_verdict,
)
from agent_skills_mcp.atlas.datasets import DatasetSource, DescribedDataset, DescribedField, RuleInScope
from agent_skills_mcp.atlas.glossary import GlossaryGrounding
from agent_skills_mcp.atlas.inference import (
    ExactFacts,
    InferenceContext,
    TraceStop,
    Writer,
    gaps_off_the_trace,
    stop_dataset,
    trace_stops,
    writers,
)
from agent_skills_mcp.atlas.ledger import TaskKind, TaskState
from agent_skills_mcp.atlas.matching import DeclaredConcept, HeldRelation, RejectedRelation
from agent_skills_mcp.atlas.merge_rules import MergeFacts
from agent_skills_mcp.atlas.merges import (
    MergedElement,
    Merges,
    MergeStatement,
    RejectedMerge,
    merge_ends,
    no_merges,
    resolve_merges,
)
from agent_skills_mcp.atlas.open_names import OpenNameCount, most_used_first, open_name_counts
from agent_skills_mcp.atlas.parts import HeldPart, PartPicture
from agent_skills_mcp.atlas.precedence import Precedence, SingleValuedField, in_field_order, single_valued_fields
from agent_skills_mcp.atlas.queries.concepts import (
    build_asset_counts_select,
    build_category_parents_select,
    build_field_declarations_select,
    build_home_glossaries_select,
    build_joins_between_select,
    build_meaning_gaps_select,
    build_stated_glossaries_select,
)
from agent_skills_mcp.atlas.queries.containers import build_missing_containers_select, build_rejected_containers_select
from agent_skills_mcp.atlas.queries.lineage import (
    downstream_select,
    inside_select,
    rule_scopes_select,
    rule_walk,
    trace_reach_select,
    under_path_select,
    upstream_select,
)
from agent_skills_mcp.atlas.queries.search import build_mentioned_keys_select
from agent_skills_mcp.atlas.queries.writes import (
    build_claim_insert,
    build_document_insert,
    build_thing_insert,
    statement_deletes,
    statement_inserts,
    utc_text,
)
from agent_skills_mcp.atlas.refs import (
    DatasetRef,
    NamespaceRef,
    Ref,
    SystemRef,
    enclosing_of,
    key_of,
    name_of,
    stored_ref,
)
from agent_skills_mcp.atlas.sources import DocumentRevision, SourceKind, SourceOrder, standings
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AccessMode,
    AnyStatement,
    Authority,
    ClassificationAssignment,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    ConceptRelationKind,
    DatasetIndex,
    Declaration,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Formula,
    Gap,
    KindOfSystem,
    Meaning,
    Name,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PartDeclaration,
    PersonRole,
    PrimaryKey,
    Relationship,
    RuleScope,
    RuleStatus,
    SameAs,
    Transformation,
    Usage,
    declaration_kind,
    declared_by,
    mentioned_by,
)
from agent_skills_mcp.atlas.submission import RuleExpression, Transcript
from agent_skills_mcp.atlas.support import HeldClaim, Support, supports_of
from agent_skills_mcp.atlas.units import DocumentText, Reader, ReaderName, ReaderVersion, Window, numbered_lines


@dataclass(frozen=True)
class RuleInForce:
    """A rule and its deciding scopes."""

    rule: str
    status: RuleStatus
    decided_by: tuple[Found, ...]
    own: bool


@dataclass(frozen=True)
class RuleGraph:
    """Rule walk result."""

    key: str
    containers: Mapping[str, str]
    sources: Mapping[str, Sequence[str]]
    scopes: Mapping[str, Mapping[str, Sequence[Found]]]


@dataclass(frozen=True)
class SeenDocument:
    """
    A seen document at the revision of its latest reading, with the thing it is about, its kind, who extracts its
    claims, and the readers that the reading recorded.
    """

    document: str
    revision: str
    about: str
    kind: str
    reader: Reader
    readers: tuple[ReaderVersion, ...]


def readers_text(readers: Iterable[ReaderVersion]) -> str:
    """The stored form of the readers of a reading: a JSON object of each version by reader name, keys sorted."""
    return json.dumps({found.reader.value: found.version for found in readers}, sort_keys=True)


def parse_readers(stored: str) -> tuple[ReaderVersion, ...]:
    """
    The readers of a stored reading that this version knows, in reader name order. A reader that an earlier or a
    later version names and this one does not, such as `transcript-parser`, is left out: no current reader reads
    as it did, so a document is due only by the readers of this version.
    """
    known = {reader.value: reader for reader in ReaderName}
    return tuple(
        ReaderVersion(reader=known[reader], version=version)
        for reader, version in sorted(json.loads(stored).items())
        if reader in known
    )


def seen_select(condition: ColumnElement[bool]) -> Select[str, str, str, str, str, str]:
    """The latest reading of each document whose readings meet the condition, with its revision's facts."""
    newest = (
        func.row_number()
        .over(partition_by=orm.Reading.document, order_by=(orm.Reading.recorded.desc(), orm.Reading.id.desc()))
        .label("newest")
    )
    readings = (
        select(orm.Reading.document, orm.Reading.revision, orm.Reading.readers, newest).where(condition).subquery()
    )
    return (
        select(
            readings.c.document,
            readings.c.revision,
            orm.Document.about,
            orm.Document.kind,
            orm.Document.reader,
            readings.c.readers,
        )
        .join(
            orm.Document,
            (orm.Document.document == readings.c.document) & (orm.Document.revision == readings.c.revision),
        )
        .where(readings.c.newest == 1)
        .order_by(readings.c.document)
    )


def read_seen(connection: Connection, condition: ColumnElement[bool]) -> list[SeenDocument]:
    return [
        SeenDocument(
            document=document,
            revision=revision,
            about=about,
            kind=kind,
            reader=Reader(reader),
            readers=parse_readers(readers),
        )
        for document, revision, about, kind, reader, readers in connection.execute(seen_select(condition))
    ]


@dataclass(frozen=True)
class Contained:
    key: str
    data_types: tuple[str, ...]


@dataclass(frozen=True)
class NamedDataset:
    """A named dataset."""

    key: str
    fields: tuple[str, ...]
    rules: tuple[RuleInScope, ...]


@dataclass(frozen=True)
class NamedInText:
    """Things named in a text."""

    things: tuple[str, ...]
    datasets: tuple[NamedDataset, ...]
    left_out: int


def open_names_held(connection: Connection) -> list[OpenNameCount]:
    """
    Each name of an open form with the count of its claims in force, most used first. The claims give the names, so
    a thing row that a state change removed takes no name away.
    """
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state).where(
            orm.Claim.kind.in_(("open_element", "open_field", "open_relation")),
            orm.Claim.state.in_(State.in_force_values),
        )
    )
    return most_used_first(open_name_counts(found.claim.statement for found in read_found(rows)))


def latest_reading(document: str) -> Select[int, str]:
    """Id and revision of the latest reading."""
    return (
        select(orm.Reading.id, orm.Reading.revision)
        .where(orm.Reading.document == document)
        .order_by(orm.Reading.recorded.desc(), orm.Reading.id.desc())
        .limit(1)
    )


def stale(connection: Connection, claim_id: str, document: str | None, revision: str | None) -> bool:
    """Not kept by the latest reading."""
    if document is None:
        return False
    latest = connection.execute(latest_reading(document)).one_or_none()
    if latest is None or latest.revision == revision:
        return False
    kept = select(orm.Kept.claim).where(orm.Kept.reading == latest.id, orm.Kept.claim == claim_id)
    return connection.scalar(kept) is None


@dataclass(frozen=True)
class Reach:
    """What the connection map says of one identifier. `system` None: not mapped."""

    system: str | None
    scope: str | None
    source_scopes: tuple[str, ...]
    """The scopes of the tracked system. Empty: all of it."""


def codebase_of(connection: Connection, project: str, document: str | None) -> str | None:
    """The tracked repo that holds the document. None: no repo does."""
    if document is None:
        return None
    repos = connection.scalars(
        select(orm.Tracked.key).where(
            orm.Tracked.project == project, orm.Tracked.key.startswith("codebase:"), orm.Tracked.untracked.is_(None)
        )
    )
    return next((key for key in repos if document.startswith(f"{key}/")), None)


def current_reach(connection: Connection, project: str, codebase: str | None, identifier: str) -> Reach:
    """In the code of the repo: its own connection, else the one of every repo. None: of no repo."""
    own = (
        None
        if codebase is None
        else connection.execute(
            select(orm.CodebaseConnection.system, orm.CodebaseConnection.scope).where(
                orm.CodebaseConnection.project == project,
                orm.CodebaseConnection.codebase == codebase,
                orm.CodebaseConnection.identifier == identifier,
            )
        ).one_or_none()
    )
    mapped = (
        own
        if own is not None
        else connection.execute(
            select(orm.Connection.system, orm.Connection.scope).where(
                orm.Connection.project == project, orm.Connection.identifier == identifier
            )
        ).one_or_none()
    )
    if mapped is None:
        return Reach(None, None, ())
    scopes = connection.scalar(
        select(orm.Tracked.scopes).where(
            orm.Tracked.project == project, orm.Tracked.key == mapped.system, orm.Tracked.untracked.is_(None)
        )
    )
    return Reach(mapped.system, mapped.scope, tuple(scopes or ()))


def mentions_system(connection: Connection, claim_id: str, system: str) -> bool:
    """The claim is about the system or about a thing whose key path starts with the system's name."""
    name = system.removeprefix("system:")
    keys = connection.scalars(select(orm.Mention.key).where(orm.Mention.claim == claim_id))
    return any(key == system or key.partition(":")[2].startswith(f"{name}/") for key in keys)


def assumed_reaches(connection: Connection, claim_id: str) -> dict[str, Reach]:
    """By identifier, what the claim took from the connection map."""
    rows = connection.execute(
        select(
            orm.Assumption.identifier, orm.Assumption.system, orm.Assumption.scope, orm.Assumption.source_scopes
        ).where(orm.Assumption.claim == claim_id)
    )
    return {
        identifier: Reach(system, scope, tuple(source_scopes or ()))
        for identifier, system, scope, source_scopes in rows
    }


def map_differs(connection: Connection, claim_id: str, project: str, document: str | None) -> bool:
    """The connection map no longer says, for the repo of the claim's document, what the claim took from it."""
    assumed = assumed_reaches(connection, claim_id)
    if not assumed:
        return False
    codebase = codebase_of(connection, project, document)
    return any(
        current_reach(connection, project, codebase, identifier) != reach for identifier, reach in assumed.items()
    )


def assume(connection: Connection, project: str, claim_id: str, identifiers: Iterable[str]) -> None:
    """
    The claim was stated now, under the current connection map: replace what it took from the map with the
    reach of each identifier, and recompute its state.
    """
    connection.execute(delete(orm.Assumption).where(orm.Assumption.claim == claim_id))
    document = connection.scalar(select(orm.Claim.document).where(orm.Claim.id == claim_id))
    codebase = codebase_of(connection, project, document)
    for identifier in sorted(set(identifiers)):
        reach = current_reach(connection, project, codebase, identifier)
        connection.execute(
            insert(orm.Assumption).values(
                claim=claim_id,
                identifier=identifier,
                system=reach.system,
                scope=reach.scope,
                source_scopes=list(reach.source_scopes) or None,
            )
        )
    refresh_state(connection, claim_id)


def refresh_assuming(connection: Connection, project: str, identifiers: Iterable[str]) -> frozenset[str]:
    """
    Recompute the state of the project's claims that took the reach of one of the identifiers from the connection
    map. Returns the keys that the claims whose state changed mention.
    """
    claims = list(
        connection.scalars(
            select(orm.Assumption.claim)
            .distinct()
            .join(orm.Claim, orm.Claim.id == orm.Assumption.claim)
            .where(orm.Claim.project == project, orm.Assumption.identifier.in_(list(identifiers)))
            .order_by(orm.Assumption.claim)
        )
    )
    changed: list[str] = []
    for claim_id in claims:
        before = connection.scalar(select(orm.Claim.state).where(orm.Claim.id == claim_id))
        further = refresh_state(connection, claim_id)
        if connection.scalar(select(orm.Claim.state).where(orm.Claim.id == claim_id)) != before:
            changed.append(claim_id)
        changed.extend(further)
    return mentioned_keys(connection, changed)


def restore_declaration(connection: Connection, declared: Ref, leaving: str) -> None:
    """
    A thing stays declared while another declaring claim is neither rejected nor stale. A claim that this code does
    not recognize declares nothing.
    """
    others = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .select_from(orm.Mention)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(
            orm.Mention.key == key_of(declared),
            orm.Claim.kind == declaration_kind(declared),
            orm.Claim.id != leaving,
            orm.Claim.state.in_(State.in_force_values),
        )
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    for claim_id, kind, record, state in others:
        match stored_claim(claim_id, kind, record, state):
            case Found(claim=Claim(statement=Declaration() as statement)):
                connection.execute(build_thing_insert(ClaimId(claim_id), statement))
                return
            case Found(claim=Claim(statement=statement)):
                raise TypeError(f"expected a declaration, got {statement.kind}")
            case UnrecognizedClaim():
                pass
            case _ as unreachable:
                assert_never(unreachable)


def place_open_element(connection: Connection, element: str) -> None:
    """
    The thing row of the open element `element` takes the home that the single-value choice selects among its
    declarations that are not rejected and name a home, as the lookup and the export select it. With no such
    declaration the row names no home.
    """
    held = read_found(
        connection.execute(
            select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
            .select_from(orm.Mention)
            .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
            .where(
                orm.Mention.key == element,
                orm.Claim.kind == "open_element",
                orm.Claim.state.is_not(None),
                orm.Claim.state != State.rejected.value,
            )
        )
    )
    homes: dict[ClaimId, str] = {}
    competing: SingleValuedField | None = None
    for found in held:
        match found.claim.statement:
            case OpenDeclaration(home=home) as statement:
                if home is not None:
                    homes[found.claim.id] = key_of(home)
                    competing = next(field for field in single_valued_fields(statement) if field.identity[-1] == "home")
            case statement:
                raise TypeError(f"expected an open element declaration, got {statement.kind}")
    selected = None
    if competing is not None:
        supports = read_supports(connection, (found for found in held if found.claim.id in homes))
        ordered = in_field_order((supports[claim_id] for claim_id in homes), competing)
        selected = homes[ordered[0].claim.id]
    connection.execute(update(orm.Thing).where(orm.Thing.key == element).values(container=selected))


def selected_value[S: AnyStatement](connection: Connection, key: str, kind: type[S]) -> S | None:
    """
    The statement of the kind about the thing whose value the single-value choice selects among the claims in
    force, as the lookups show it first. None: no claim in force states one.
    """
    held = [
        found
        for found in claims_about(connection, key)
        if found.state.in_force and isinstance(found.claim.statement, kind)
    ]
    fields = [field for found in held for field in single_valued_fields(found.claim.statement)]
    if not fields:
        return None
    supports = read_supports(connection, held)
    selected = in_field_order(supports.values(), fields[0])[0]
    statement = selected.claim.statement
    if not isinstance(statement, kind):
        raise TypeError(f"expected a {kind.__name__}, got {statement.kind}")
    return statement


def read_picture(connection: Connection, codebase: str) -> PartPicture:
    """The selected description of the codebase and each part of it in force, with its prefixes and description."""

    def described(key: str) -> str | None:
        description = selected_value(connection, key, Description)
        return None if description is None else description.text

    parts: list[HeldPart] = []
    for key in connection.scalars(
        select(orm.Thing.key).where(orm.Thing.kind == "part", orm.Thing.container == codebase).order_by(orm.Thing.key)
    ):
        declaration = selected_value(connection, key, PartDeclaration)
        if declaration is not None:
            parts.append(HeldPart(key, declaration.prefixes, described(key)))
    return PartPicture(codebase, described(codebase), tuple(parts))


def document_parts(connection: Connection, documents: Iterable[str]) -> dict[str, str | None]:
    """
    By each document that is a file of a codebase, the key of its part, or None when no part holds it. A document
    of another source is left out.
    """
    listed = list(documents)
    codebases = sorted({document.split("/", 1)[0] for document in listed if document.startswith("codebase:")})
    pictures = [read_picture(connection, codebase) for codebase in codebases]
    return {
        document: None if context.part is None else context.part.key
        for document in listed
        for picture in pictures
        if (context := picture.context_of(document)) is not None
    }


def names_of(connection: Connection, keys: Iterable[str]) -> dict[str, list[str]]:
    """
    By key, the names that find the thing by text: the last name of its key, the name of its thing row, the names
    that name statements in force give it, and for a concept its abbreviations in force.
    """
    wanted = sorted(set(keys))
    names: dict[str, list[str]] = {key: [name_of(stored_ref(key))] for key in wanted}
    for part in batched(wanted, 500):
        rows = union_all(
            select(orm.Thing.key, orm.Thing.name).where(orm.Thing.key.in_(part)),
            select(orm.Name.subject, orm.Name.name).where(orm.Name.subject.in_(part)),
            select(orm.Abbreviation.concept, orm.Abbreviation.text).where(orm.Abbreviation.concept.in_(part)),
        )
        for key, name in connection.execute(rows):
            names[key].append(name)
    return {key: list(dict.fromkeys(listed)) for key, listed in names.items()}


def datasets_declared_outside(connection: Connection, codebase: str) -> list[str]:
    """
    The datasets that a declaration in force from another source declares: a claim that cites no file of the
    codebase.
    """
    prefix = f"{codebase}/"
    return list(
        connection.scalars(
            select(orm.Mention.key)
            .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
            .where(
                orm.Claim.kind == "dataset",
                orm.Claim.state.in_(State.in_force_values),
                or_(orm.Claim.document.is_(None), func.substr(orm.Claim.document, 1, len(prefix)) != prefix),
            )
            .distinct()
            .order_by(orm.Mention.key)
        )
    )


def declared_concepts(connection: Connection) -> list[str]:
    return list(connection.scalars(select(orm.Thing.key).where(orm.Thing.kind == "concept").order_by(orm.Thing.key)))


def stored_texts(connection: Connection, codebase: str) -> dict[str, str]:
    """By its path below the root, the stored text of each file of the codebase at its latest reading, if not gone."""
    prefix = f"{codebase}/"
    texts = {
        seen.document.removeprefix(prefix): stored_text(connection, seen.document, seen.revision)
        for seen in documents_below(connection, codebase)
    }
    return {path: text for path, text in texts.items() if text}


def basis_out_of_force(connection: Connection, claim_id: str) -> bool:
    """A claim that the claim rests on is not in force. A claim that rests on none is not inferred."""
    return bool(
        connection.scalar(
            select(
                select(orm.RestsOn.basis)
                .join(orm.Claim, orm.Claim.id == orm.RestsOn.basis)
                .where(orm.RestsOn.claim == claim_id, orm.Claim.state.not_in(State.in_force_values))
                .exists()
            )
        )
    )


def latest_mark(connection: Connection, claim_id: str) -> str | None:
    """The latest inference mark of a claim: `withdrawn` or `restated`. None: it has none."""
    return connection.scalar(
        select(orm.InferenceMark.mark)
        .where(orm.InferenceMark.claim == claim_id)
        .order_by(orm.InferenceMark.id.desc())
        .limit(1)
    )


def refresh_state(connection: Connection, claim_id: str) -> list[str]:
    """
    Recompute state. Rejected stays. A claim that this code does not recognize gets its state from its verdicts and
    the readings of its document, and this code never deletes or writes a row of the statement tables for it. A
    claim whose state this code does not know keeps it.

    An inferred claim is stale while a claim that it rests on is not in force, and while its latest inference mark
    withdraws it unless a person's latest verdict upholds it: its state follows its basis. When a claim enters or
    leaves force, the state of each claim that rests on it is computed again. Returns the ids of those claims whose
    state changed.
    """
    kind, record, old, document, revision, project, evidence_kind = connection.execute(
        select(
            orm.Claim.kind,
            orm.Claim.record,
            orm.Claim.state,
            orm.Claim.document,
            orm.Claim.revision,
            orm.Claim.project,
            orm.Claim.evidence_kind,
        ).where(orm.Claim.id == claim_id)
    ).one()
    if old is not None and old not in {state.value for state in State}:
        return []
    # A person's latest verdict decides. A verdict of an outcome that this code does not know counts for nothing.
    known = orm.Verdict.outcome.in_(["upheld", "rejected"])
    decided = connection.scalar(
        select(orm.Verdict.outcome)
        .where(orm.Verdict.claim == claim_id, orm.Verdict.producer_kind == "person", known)
        .order_by(orm.Verdict.recorded.desc(), orm.Verdict.id.desc())
        .limit(1)
    )
    outcomes = (
        [decided]
        if decided is not None
        else sorted(
            connection.scalars(select(orm.Verdict.outcome).distinct().where(orm.Verdict.claim == claim_id, known))
        )
    )
    inferred = evidence_kind == "inference"
    basis_out = inferred and basis_out_of_force(connection, claim_id)
    # A person who upheld an inferred claim keeps it against a run that no longer states it, as a quote keeps a
    # passage that a person upheld.
    withdrawn = inferred and decided != "upheld" and latest_mark(connection, claim_id) == "withdrawn"
    match outcomes:
        case ["rejected"]:
            new = State.rejected
        case _ if (
            stale(connection, claim_id, document, revision)
            or map_differs(connection, claim_id, project, document)
            or basis_out
            or withdrawn
        ):
            new = State.stale
        case []:
            new = State.unverified
        case ["upheld"]:
            new = State.upheld
        case _:
            new = State.contested
    was_in_force = old in State.in_force_values
    open_element: str | None = None
    match stored_claim(claim_id, kind, record, new):
        case Found(claim=held):
            match held.statement:
                case OpenDeclaration(ref=element):
                    open_element = key_of(element)
                case _:
                    pass
            if was_in_force and not new.in_force:
                for statement in statement_deletes(claim_id):
                    connection.execute(statement)
                declared = declared_by(held.statement)
                if declared is not None:
                    restore_declaration(connection, declared, claim_id)
            if new.in_force and not was_in_force:
                for statement in statement_inserts(held):
                    connection.execute(statement)
        case UnrecognizedClaim():
            pass
        case _ as unreachable:
            assert_never(unreachable)
    connection.execute(update(orm.Claim).where(orm.Claim.id == claim_id).values(state=new))
    if open_element is not None:
        place_open_element(connection, open_element)
    # A claim without a state is new, and no claim rests on it yet: a claim can rest only on a stored claim.
    if old is None or was_in_force == new.in_force:
        return []
    changed: list[str] = []
    for dependent in connection.scalars(
        select(orm.RestsOn.claim).where(orm.RestsOn.basis == claim_id).order_by(orm.RestsOn.claim)
    ).all():
        before = connection.scalar(select(orm.Claim.state).where(orm.Claim.id == dependent))
        further = refresh_state(connection, dependent)
        if connection.scalar(select(orm.Claim.state).where(orm.Claim.id == dependent)) != before:
            changed.append(dependent)
        changed.extend(further)
    return changed


def mark_inferences(connection: Connection, restated: Iterable[str], withdrawn: Iterable[str]) -> list[str]:
    """
    An inference run stated the `restated` claims again and no longer states the `withdrawn` ones. A restated
    claim whose latest mark withdraws it gets a restated mark; a withdrawn claim whose latest mark does not withdraw
    it gets a withdrawn mark. Returns the ids of the claims whose state changed.
    """
    marked = [
        *((claim_id, "restated") for claim_id in restated if latest_mark(connection, claim_id) == "withdrawn"),
        *((claim_id, "withdrawn") for claim_id in withdrawn if latest_mark(connection, claim_id) != "withdrawn"),
    ]
    changed: list[str] = []
    for claim_id, mark in marked:
        before = connection.scalar(select(orm.Claim.state).where(orm.Claim.id == claim_id))
        connection.execute(insert(orm.InferenceMark).values(claim=claim_id, mark=mark))
        further = refresh_state(connection, claim_id)
        if connection.scalar(select(orm.Claim.state).where(orm.Claim.id == claim_id)) != before:
            changed.append(claim_id)
        changed.extend(further)
    return changed


def subjects_of(claim: Claim) -> list[str]:
    """Claim subjects."""
    declared = declared_by(claim.statement)
    refs = mentioned_by(claim.statement) if declared is None else (declared,)
    return list(dict.fromkeys(key_of(ref) for ref in refs))


def add_documents(connection: Connection, sources: Iterable[DocumentText]) -> None:
    for source in sources:
        connection.execute(build_document_insert(source))


def about_of(connection: Connection, document: str, revision: str) -> str:
    return connection.execute(
        select(orm.Document.about).where(orm.Document.document == document, orm.Document.revision == revision)
    ).scalar_one()


def add_claims(connection: Connection, project: str, claims: Iterable[Claim]) -> list[str]:
    """Ids of new claims."""
    added: list[str] = []
    for claim in claims:
        if connection.execute(build_claim_insert(project, claim)).rowcount:
            connection.execute(insert(orm.Mention), [{"claim": claim.id, "key": key} for key in subjects_of(claim)])
            basis = basis_of(claim.evidence)
            if basis:
                connection.execute(insert(orm.RestsOn), [{"claim": claim.id, "basis": rested} for rested in basis])
            refresh_state(connection, claim.id)
            added.append(claim.id)
    return added


def add_verdicts(connection: Connection, verdicts: Iterable[Upheld | Rejected]) -> list[str]:
    """Ids of the judged claims."""
    judged: list[str] = []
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
        judged.extend((verdict.claim, *refresh_state(connection, verdict.claim)))
    return judged


def add_readings(connection: Connection, project: str, readings: Iterable[Reading]) -> list[str]:
    """Ids of claims of read documents."""
    documents: set[str] = set()
    for reading in readings:
        reading_id = connection.execute(
            insert(orm.Reading)
            .values(
                project=project,
                document=reading.document,
                revision=reading.revision,
                producer_name=reading.producer.name,
                recorded=utc_text(reading.recorded),
                readers=readers_text(reading.readers),
            )
            .returning(orm.Reading.id)
        ).scalar_one()
        if reading.kept:
            connection.execute(insert(orm.Kept), [{"reading": reading_id, "claim": claim} for claim in reading.kept])
        documents.add(reading.document)
    refreshed: list[str] = []
    for document in sorted(documents):
        for claim_id in connection.scalars(select(orm.Claim.id).where(orm.Claim.document == document)).all():
            refreshed.extend((claim_id, *refresh_state(connection, claim_id)))
    return refreshed


def mentioned_keys(connection: Connection, claim_ids: Iterable[str]) -> frozenset[str]:
    """The keys that the claims mention. Each query reads at most 500 claims, below the limit of query parameters."""
    return frozenset(
        key
        for part in batched(sorted(set(claim_ids)), 500)
        for key in connection.scalars(build_mentioned_keys_select(part))
    )


def add_records(
    connection: Connection,
    project: str,
    claims: Iterable[Claim] = (),
    verdicts: Iterable[Upheld | Rejected] = (),
    readings: Iterable[Reading] = (),
    restated: Iterable[str] = (),
    withdrawn: Iterable[str] = (),
) -> frozenset[str]:
    """Keys mentioned by changed claims. `restated` and `withdrawn`: what an inference run found of its claims."""
    touched = [
        *add_claims(connection, project, claims),
        *add_verdicts(connection, verdicts),
        *add_readings(connection, project, readings),
        *mark_inferences(connection, restated, withdrawn),
    ]
    return mentioned_keys(connection, touched)


def container_chain(thing: str, containers: Mapping[str, str]) -> list[str]:
    """The thing and its containers, nearest first. Stops at a cycle."""
    chain = [thing]
    while chain[-1] in containers and containers[chain[-1]] not in chain:
        chain.append(containers[chain[-1]])
    return chain


def with_key_paths(containers: Mapping[str, str]) -> dict[str, str]:
    """
    Containers, with each dataset in the namespaces its key path names, then the system. A key that this code does
    not know, such as one that a newer version wrote, adds no container.
    """
    enclosing = dict(containers)
    pending = list(containers)
    while pending:
        inner = pending.pop()
        try:
            ref = stored_ref(inner)
        except ValueError:
            continue
        match ref:
            case DatasetRef() | NamespaceRef() as ref if (outer := enclosing_of(ref)) is not None:
                outer_key = key_of(outer)
                if outer_key not in enclosing:
                    pending.append(outer_key)
                enclosing[inner] = outer_key
            case _:
                pass
    return enclosing


def things_inside(connection: Connection, key: str) -> set[str]:
    """Keys of the things inside the thing, at any depth, so that a system includes its parts."""
    return set(connection.scalars(inside_select(key)))


def nearest_scopes(graph: RuleGraph, by_scope: Mapping[str, Sequence[Found]]) -> list[Found]:
    """Nearest scope wins."""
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
    """Rules reaching key. Nearest scope wins."""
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
    """Rules in force for a thing."""
    walk = rule_walk(key, ignored_document)
    containers = with_key_paths(
        {inner: outer for inner, outer in connection.execute(walk.containers) if outer is not None}
    )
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
    for rule, scope, claim_id, kind, record, state in connection.execute(
        rule_scopes_select(sorted(reached), ignored_document)
    ):
        scopes[rule][scope].extend(read_found([(claim_id, kind, record, state)]))
    return rules_reaching(RuleGraph(key=key, containers=containers, sources=sources, scopes=scopes))


def rules_in_scope(connection: Connection, key: str, ignored_document: str | None = None) -> list[RuleInScope]:
    """Rules in force, with expressions."""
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
    """Rules scoped on dataset or container."""
    return [
        RuleExpression(rule=rule.rule, expression=rule.expression)
        for rule in rules_in_scope(connection, dataset_key)
        if rule.status is RuleStatus.required and rule.own
    ]


def read_found(rows: Iterable[tuple[str, str, str, str | None]]) -> list[Found]:
    """
    The claims of claim rows with their states. A typed read leaves out each claim that this code does not
    recognize: the lookup of a thing and the export list it.
    """
    found: list[Found] = []
    for claim_id, kind, record, state in rows:
        match stored_claim(claim_id, kind, record, state):
            case Found() as held:
                found.append(held)
            case UnrecognizedClaim():
                pass
            case _ as unreachable:
                assert_never(unreachable)
    return found


def read_unrecognized(rows: Iterable[tuple[str, str, str, str | None]]) -> list[UnrecognizedClaim]:
    """The claims of claim rows that this code does not recognize, with their states as stored."""
    found: list[UnrecognizedClaim] = []
    for claim_id, kind, record, state in rows:
        match stored_claim(claim_id, kind, record, state):
            case UnrecognizedClaim() as unrecognized:
                found.append(unrecognized)
            case Found():
                pass
            case _ as unreachable:
                assert_never(unreachable)
    return found


def unrecognized_about(connection: Connection, key: str) -> list[UnrecognizedClaim]:
    """Each claim about one thing that this code does not recognize."""
    return read_unrecognized(connection.execute(claims_about_select(key)))


def latest_revision(connection: Connection, document: str) -> str | None:
    """None if unseen."""
    row = connection.execute(latest_reading(document)).one_or_none()
    return None if row is None else row.revision


def upstream_of(connection: Connection, keys: Iterable[str]) -> list[Found]:
    """Field follows dataset."""
    return read_found(connection.execute(upstream_select(list(keys))))


def downstream_of(connection: Connection, keys: Iterable[str]) -> list[Found]:
    """Dataset includes fields."""
    return read_found(connection.execute(downstream_select(list(keys))))


def words_of(text: str) -> list[str]:
    """Lower-case identifier words."""
    return re.findall(r"\w+", text.casefold())


def things_named_in(connection: Connection, text: str, limit: int) -> NamedInText:
    """Things named in text. Field need dataset."""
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
    """Processes and rules declared."""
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
    """Seen documents of a home."""
    prefix = f"{home_key}/"
    # substr, not like: like ignores case and reads % and _ as patterns.
    return read_seen(connection, func.substr(orm.Reading.document, 1, len(prefix)) == prefix)


def seen_renderings(connection: Connection) -> list[SeenDocument]:
    """The dataset renderings at the revisions of their latest readings."""
    renderings = select(orm.Document.document).where(orm.Document.kind == SourceKind.rendering)
    return [
        seen
        for seen in read_seen(connection, orm.Reading.document.in_(renderings))
        if seen.kind == SourceKind.rendering
    ]


def replaceable_by_infer_run(dataset_key: str) -> Select[str]:
    """
    The ids of the claims that the completion of an infer task of the dataset can withdraw: the inferred claims
    that a run of an infer task of the dataset stated, without those whose latest person verdict upholds them. The
    claim-task result hides them and the completion withdraws them, so the two never differ.
    """
    return (
        select(orm.InferredIn.claim)
        .distinct()
        .where(orm.InferredIn.dataset == dataset_key, not_upheld_by_a_person(orm.InferredIn.claim))
    )


def not_upheld_by_a_person(claim: SQLColumnExpression[str]) -> ColumnElement[bool]:
    """The latest verdict of a person on the claim does not uphold it, or no person judged it."""
    latest_person_outcome = (
        select(orm.Verdict.outcome)
        .where(
            orm.Verdict.claim == claim,
            orm.Verdict.producer_kind == "person",
            orm.Verdict.outcome.in_(["upheld", "rejected"]),
        )
        .order_by(orm.Verdict.recorded.desc(), orm.Verdict.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    return func.coalesce(latest_person_outcome, "") != "upheld"


def inference_context(connection: Connection, dataset_key: str) -> InferenceContext:
    """
    The claims in force about a member of the group of merges of the dataset or one of their fields, oldest first;
    the processes that write a member of the group or one of their fields, each with its access claims; and where
    the upstream trace of the group stops. A stop on another group has its own task when an infer task exists for a
    member of that group. A run of an infer task states the dataset anew: each part is computed as if the claims
    that its completion can withdraw (`replaceable_by_infer_run`) were not in force.
    """
    replaceable = frozenset(connection.scalars(replaceable_by_infer_run(dataset_key)))
    merges = read_merges(connection)
    group = merges.group(dataset_key)
    fields = list(
        connection.scalars(
            select(orm.Thing.key)
            .where(orm.Thing.container.in_(group), orm.Thing.kind == "field")
            .order_by(orm.Thing.key)
        )
    )
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.state.in_(State.in_force_values),
            orm.Claim.id.in_(select(orm.Mention.claim).where(orm.Mention.key.in_([*group, *fields]))),
        )
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    stops = upstream_trace_stops(connection, dataset_key, replaceable, merges)
    others = sorted({stop.dataset for stop in stops} - {merges.kept(dataset_key)})
    with_tasks = connection.scalars(
        select(orm.Task.document)
        .distinct()
        .where(
            orm.Task.kind == TaskKind.infer,
            orm.Task.document.in_(sorted({member for other in others for member in merges.group(other)})),
        )
    )
    return InferenceContext(
        facts=tuple(found for found in read_found(rows) if found.claim.id not in replaceable),
        trace_stops=tuple(stops),
        writers=tuple(writers_of(connection, [*group, *fields], replaceable)),
        own_tasks=frozenset(merges.kept(document) for document in with_tasks),
    )


def upstream_trace_stops(
    connection: Connection, dataset_key: str, left_out: AbstractSet[str], merges: Merges
) -> list[TraceStop]:
    """
    The datasets where the upstream trace of the group of merges of the dataset stops: each member of the group and
    each declared dataset that the trace reaches (`trace_reach_select`), whose group the derivations in force do not
    feed. A trace that reaches one member of a group goes on from each member of that group. Each stop is named by
    the kept key of its group. The derivation claims of `left_out` count as not in force: an infer task leaves out
    what its completion can withdraw, a lookup nothing.
    """
    keys = set(merges.group(dataset_key))
    while True:
        reached = set(connection.scalars(trace_reach_select(sorted(keys), left_out)))
        more = {member for key in reached for member in merges.group(key)} - reached
        if not more:
            break
        keys |= more
    declared = connection.scalars(
        select(orm.Thing.key).where(orm.Thing.kind == "dataset", orm.Thing.key.in_(sorted(reached)))
    )
    datasets = sorted({*merges.group(dataset_key), *declared})
    return unfed_datasets(connection, datasets, left_out, merges)


def unfed_datasets(
    connection: Connection, datasets: Sequence[str], left_out: AbstractSet[str], merges: Merges
) -> list[TraceStop]:
    """
    The groups of merges of `datasets` that the derivations in force do not feed, each as a stop named by its kept
    key (`trace_stops`). A group is fed when a derivation gives a member of the group, or a field of a member. A
    field that no merge holds counts for the group of its dataset. The declared fields of a group are the fields of
    all its members, each as its kept key, each once. A stop lists the declared fields that no derivation gives when
    a derivation gives some. The derivation claims of `left_out` count as not in force.
    """
    members = sorted({member for dataset in datasets for member in merges.group(dataset)})
    declared = connection.execute(
        select(orm.Thing.container, orm.Thing.key)
        .where(orm.Thing.container.in_(members), orm.Thing.kind == "field")
        .order_by(orm.Thing.key)
    ).all()
    feeding = read_found(
        connection.execute(
            select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
            .join(orm.Derivation, orm.Derivation.claim == orm.Claim.id)
            .join(orm.Thing, orm.Thing.key == orm.Derivation.target, isouter=True)
            .where(
                orm.Derivation.target.in_(members) | orm.Thing.container.in_(members),
                orm.Claim.id.not_in(sorted(left_out)),
            )
            .order_by(orm.Claim.recorded, orm.Claim.id)
        )
    )
    derivations: list[Derivation] = []
    for found in feeding:
        match found.claim.statement:
            case Derivation() as derivation:
                derivations.append(derivation)
            case other:
                raise TypeError(f"{found.claim.id} is a {other.kind}, not a derivation")
    fields_by_group = {
        merges.kept(member): sorted(
            {merges.kept(key) for container, key in declared if container in merges.group(member)}
        )
        for member in members
    }
    return trace_stops(fields_by_group, derivations, merges)


def writers_of(connection: Connection, assets: Sequence[str], left_out: AbstractSet[str]) -> list[Writer]:
    """
    The processes that write one of the assets, each with its access claims in force, oldest first, and whether
    it reads an asset other than these. The access claims of `left_out` count as not in force.
    """
    writing = select(orm.Access.process).where(
        orm.Access.asset.in_(assets), orm.Access.mode == "write", orm.Access.claim.not_in(sorted(left_out))
    )
    rows = connection.execute(
        select(orm.Access.process, orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .join(orm.Claim, orm.Claim.id == orm.Access.claim)
        .where(orm.Access.process.in_(writing), orm.Access.claim.not_in(sorted(left_out)))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    ).all()
    return writers(
        (
            (process, found)
            for process, claim_id, kind, record, state in rows
            for found in read_found([(claim_id, kind, record, state)])
        ),
        frozenset(assets),
    )


def seen_document(connection: Connection, document: str) -> SeenDocument | None:
    """None if unseen."""
    return next(iter(read_seen(connection, orm.Reading.document == document)), None)


def stored_text(connection: Connection, document: str, revision: str) -> str:
    return connection.execute(
        select(orm.Document.text).where(orm.Document.document == document, orm.Document.revision == revision)
    ).scalar_one()


def document_kind(connection: Connection, document: str, revision: str) -> str:
    """The source kind that the store records for a document revision."""
    return connection.execute(
        select(orm.Document.kind).where(orm.Document.document == document, orm.Document.revision == revision)
    ).scalar_one()


def assets_with_meaning(connection: Connection, keys: Iterable[str]) -> set[str]:
    """The keys among `keys` that a meaning claim in force has as its asset."""
    return set(
        connection.scalars(
            select(orm.Meaning.asset)
            .join(orm.Claim, orm.Claim.id == orm.Meaning.claim)
            .where(orm.Meaning.asset.in_(sorted(set(keys))), orm.Claim.state.in_(State.in_force_values))
        )
    )


def transcript_of(connection: Connection, document: str, revision: str) -> Transcript | None:
    """The stored text of a document revision by line, when its source kind is transcript."""
    kind, stored = connection.execute(
        select(orm.Document.kind, orm.Document.text).where(
            orm.Document.document == document, orm.Document.revision == revision
        )
    ).one()
    return Transcript(tuple(numbered_lines(stored))) if kind == SourceKind.transcript else None


def person_names(connection: Connection) -> dict[str, frozenset[str]]:
    """
    By key, each declared person in force with its names in force: the name of each of its declarations and each
    name that a name statement gives it.
    """
    declared = select(orm.Thing.key).where(orm.Thing.kind == "person")
    names: dict[str, set[str]] = {key: set() for key in connection.scalars(declared)}
    for person, name in connection.execute(
        union_all(
            select(orm.Person.person, orm.Person.name).where(orm.Person.person.in_(declared)),
            select(orm.Name.subject, orm.Name.name).where(orm.Name.subject.in_(declared)),
        )
    ):
        names[person].add(name)
    return {key: frozenset(written) for key, written in names.items()}


def rejected_persons(connection: Connection) -> frozenset[str]:
    """The keys of the persons with a declaration claim that a person rejected."""
    return frozenset(
        connection.scalars(
            select(orm.Mention.key)
            .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
            .where(
                orm.Claim.kind == "person",
                orm.Claim.state == State.rejected.value,
                orm.Mention.key.like("person:%"),
            )
        )
    )


def write_speakers(connection: Connection, speakers: Mapping[str, str]) -> None:
    """Set the speaker of each claim, by claim id, to the person key. The latest write for a claim decides its row."""
    if not speakers:
        return
    statement = sqlite_insert(orm.Speaker)
    connection.execute(
        statement.on_conflict_do_update(index_elements=[orm.Speaker.claim], set_={"person": statement.excluded.person}),
        [{"claim": claim, "person": person} for claim, person in speakers.items()],
    )


def find_things(connection: Connection, text: str) -> list[str]:
    """Fuzzy name search. An open element is also found by its kind name."""

    def joined_with_spaces(value: SQLColumnExpression[str] | str) -> ColumnElement[str]:
        return func.replace(func.replace(func.lower(value), "_", " "), "-", " ")

    def holds_text(column: SQLColumnExpression[str]) -> ColumnElement[bool]:
        return func.instr(joined_with_spaces(column), joined_with_spaces(text)) > 0

    found = union(
        select(orm.Thing.key.label("key")).where(holds_text(orm.Thing.name)),
        select(orm.Name.subject).where(holds_text(orm.Name.name)),
        select(orm.Description.subject).where(holds_text(orm.Description.text)),
        select(orm.Abbreviation.concept).where(holds_text(orm.Abbreviation.text)),
        select(orm.Glossary.glossary).where(holds_text(orm.Glossary.name)),
        select(orm.Category.category).where(holds_text(orm.Category.name)),
        select(orm.Thing.key).where(orm.Thing.kind == "open_element", holds_text(orm.Thing.key)),
    ).subquery()
    return list(connection.scalars(select(found.c.key).order_by(found.c.key)))


def datasets_in_namespace(connection: Connection, key: str) -> list[str]:
    """Datasets whose key path puts them right in the namespace. None for another kind."""
    if not key.startswith("namespace:"):
        return []
    return [
        dataset
        for dataset in connection.scalars(under_path_select(key))
        if (outer := enclosing_of(stored_ref(dataset))) is not None and key_of(outer) == key
    ]


def contents_of(connection: Connection, key: str) -> list[Contained]:
    """Contained things, each with its data types, the selected one first."""
    rows = connection.execute(
        select(orm.Thing.key, orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .select_from(orm.Thing)
        .outerjoin(orm.Mention, orm.Mention.key == orm.Thing.key)
        .outerjoin(
            orm.Claim,
            (orm.Claim.id == orm.Mention.claim)
            & (orm.Claim.kind == orm.Thing.kind)
            & (orm.Claim.state != State.rejected.value),
        )
        .where((orm.Thing.container == key) | orm.Thing.key.in_(datasets_in_namespace(connection, key)))
        .order_by(orm.Thing.key, orm.Claim.id)
    )
    declarations: dict[str, list[Found]] = {}
    for contained, claim_id, kind, record, state in rows:
        declarations.setdefault(contained, []).extend(
            () if claim_id is None else read_found([(claim_id, kind, record, state)])
        )
    data_types = data_types_in_order(connection, declarations)
    return [Contained(key=contained, data_types=data_types[contained]) for contained in declarations]


def read_field_data_types(connection: Connection, keys: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """By field key, the data types of its declarations that are not rejected, the selected one first."""
    declarations: defaultdict[str, list[Found]] = defaultdict(list)
    for field, claim_id, kind, record, state in connection.execute(build_field_declarations_select(sorted(set(keys)))):
        declarations[field].extend(read_found([(claim_id, kind, record, state)]))
    return data_types_in_order(connection, declarations)


def data_types_in_order(
    connection: Connection, declarations: Mapping[str, Sequence[Found]]
) -> dict[str, tuple[str, ...]]:
    """
    By thing key, the data types that its declarations give, in the order of the field, as the export selects one:
    the selected data type first.
    """
    supports = read_supports(connection, (found for held in declarations.values() for found in held))
    ordered: dict[str, tuple[str, ...]] = {}
    for key, held in declarations.items():
        typed: dict[ClaimId, str] = {}
        field: SingleValuedField | None = None
        for found in held:
            match found.claim.statement:
                case FieldDeclaration(data_type=str() as data_type) as statement:
                    typed[found.claim.id] = data_type
                    (field,) = single_valued_fields(statement)
                case (
                    Declaration()
                    | Name()
                    | Description()
                    | Derivation()
                    | Access()
                    | Meaning()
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
                    | Relationship()
                    | RuleScope()
                    | Formula()
                    | Gap()
                    | OpenFieldValue()
                    | OpenRelation()
                    | SameAs()
                ):
                    pass
                case _:
                    assert_never(found.claim.statement)
        if field is None:
            ordered[key] = ()
            continue
        in_order = in_field_order((supports[claim] for claim in typed), field)
        ordered[key] = tuple(dict.fromkeys(typed[support.claim.id] for support in in_order))
    return ordered


def count_assets(connection: Connection, concepts: Iterable[str]) -> dict[str, int]:
    """Unstored concept absent."""
    return dict(connection.execute(build_asset_counts_select(sorted(set(concepts)))).all())


def read_joins_between(connection: Connection, datasets: Iterable[str]) -> list[Found]:
    return read_found(connection.execute(build_joins_between_select(sorted(set(datasets)))))


def read_meaning_gaps(connection: Connection, datasets: Iterable[str]) -> list[Found]:
    return read_found(connection.execute(build_meaning_gaps_select(sorted(set(datasets)))))


def grouped(rows: Iterable[tuple[str, str]]) -> dict[str, frozenset[str]]:
    groups: defaultdict[str, set[str]] = defaultdict(set)
    for key, value in rows:
        groups[key].add(value)
    return {key: frozenset(values) for key, values in groups.items()}


def read_home_glossaries(connection: Connection, concepts: Iterable[str]) -> dict[str, frozenset[str]]:
    """By concept, the default glossary of the project of each of its declarations in force."""
    return grouped(connection.execute(build_home_glossaries_select(sorted(set(concepts)))))


def read_glossary_grounding(connection: Connection, project: str, concepts: Iterable[str]) -> GlossaryGrounding:
    """What the glossary checks of a submission by the project need, for the concepts that it names."""
    named = sorted(set(concepts))
    return GlossaryGrounding(
        parents=grouped(
            (category, parent)
            for category, parent in connection.execute(build_category_parents_select())
            if parent is not None
        ),
        stated_glossaries=grouped(connection.execute(build_stated_glossaries_select(named))),
        home_glossaries=read_home_glossaries(connection, named),
        default_glossary=connection.execute(
            select(orm.DefaultGlossary.glossary).where(orm.DefaultGlossary.project == project)
        ).scalar_one(),
    )


def codebases_of_others(connection: Connection, project: str) -> frozenset[str]:
    """Codebases another project declared."""
    return frozenset(
        connection.scalars(
            select(orm.Thing.key)
            .join(orm.Claim, orm.Claim.id == orm.Thing.claim)
            .where(orm.Thing.kind == "codebase", orm.Claim.project != project)
        )
    )


def declared_keys(connection: Connection) -> frozenset[str]:
    """Keys declared by claims neither rejected nor stale."""
    return frozenset(connection.scalars(select(orm.Thing.key)))


def settled_containers(connection: Connection, keys: Iterable[str], producer: Script) -> frozenset[str]:
    """
    The keys among `keys` that need no path container claim: a claim in force declares the thing, or a person
    rejected a path container claim of `producer` for it.
    """
    wanted = sorted(set(keys))
    declared = connection.scalars(select(orm.Thing.key).where(orm.Thing.key.in_(wanted)))
    rejected = connection.scalars(build_rejected_containers_select(producer).where(orm.Mention.key.in_(wanted)))
    return frozenset((*declared, *rejected))


def read_earlier_keys(connection: Connection) -> frozenset[str]:
    """The keys that an earlier version stored, of each kind whose key holds a bare name."""
    return frozenset(connection.scalars(select(orm.EarlierKey.key)))


@dataclass(frozen=True)
class RemovedClaims:
    claims: int
    verdicts: int


def remove_extracted_claims(connection: Connection, project: str) -> RemovedClaims:
    """
    Delete the project's claims that agents made from passages or inferred, and each claim that rests on one of them,
    with their rows and verdicts, and the verdicts of agents on the project's other claims. A thing they declared
    stays while another claim declares it.
    """
    removed = (
        select(orm.Claim.id.label("id"))
        .where(
            orm.Claim.project == project,
            orm.Claim.producer_kind == "agent",
            orm.Claim.evidence_kind.in_(["passage", "inference"]),
        )
        .cte("removed", recursive=True)
    )
    removed = removed.union(select(orm.RestsOn.claim).join(removed, orm.RestsOn.basis == removed.c.id))
    # Read once, before the first delete: the query follows `rests_on`, which the deletes empty.
    extracted = sorted(connection.scalars(select(removed.c.id)))
    of_project = select(orm.Claim.id).where(orm.Claim.project == project)
    judged = sorted(
        set(
            connection.scalars(
                select(orm.Verdict.claim)
                .distinct()
                .where(orm.Verdict.producer_kind == "agent", orm.Verdict.claim.in_(of_project))
            )
        )
        - set(extracted)
    )
    rows = [
        row
        for part in batched(extracted, 500)
        for row in connection.execute(
            select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state).where(orm.Claim.id.in_(part))
        ).all()
    ]
    agent_verdicts = (orm.Verdict.producer_kind == "agent") & orm.Verdict.claim.in_(of_project)
    verdicts = connection.scalar(select(func.count()).select_from(orm.Verdict).where(agent_verdicts)) or 0
    connection.execute(delete(orm.Verdict).where(agent_verdicts))
    for part in batched(extracted, 500):
        verdicts += connection.execute(delete(orm.Verdict).where(orm.Verdict.claim.in_(part))).rowcount
    declared = {
        key_of(ref): ref
        for found in read_found(rows)
        if found.state.in_force
        for ref in [declared_by(found.claim.statement)]
        if ref is not None
    }
    for claim_id, _, _, _ in rows:
        for statement in statement_deletes(claim_id):
            connection.execute(statement)
    for part in batched(extracted, 500):
        connection.execute(delete(orm.Kept).where(orm.Kept.claim.in_(part)))
        connection.execute(delete(orm.RestsOn).where(orm.RestsOn.claim.in_(part)))
        connection.execute(delete(orm.InferenceMark).where(orm.InferenceMark.claim.in_(part)))
        connection.execute(delete(orm.InferredIn).where(orm.InferredIn.claim.in_(part)))
        connection.execute(delete(orm.Mention).where(orm.Mention.claim.in_(part)))
        connection.execute(delete(orm.Assumption).where(orm.Assumption.claim.in_(part)))
        connection.execute(delete(orm.Speaker).where(orm.Speaker.claim.in_(part)))
        connection.execute(delete(orm.Claim).where(orm.Claim.id.in_(part)))
    for ref in declared.values():
        restore_declaration(connection, ref, "")
    for claim_id in judged:
        refresh_state(connection, claim_id)
    return RemovedClaims(claims=len(rows), verdicts=verdicts)


def exact_facts(connection: Connection, project: str) -> ExactFacts:
    """The project's field declarations, primary keys, joins, foreign keys and indexes in force."""
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.project == project,
            orm.Claim.kind.in_(("field", "primary_key", "relationship", "foreign_key", "index")),
            orm.Claim.state.in_(State.in_force_values),
        )
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    found = read_found(rows)
    # A rejected claim with a person's verdict: the latest verdict of a person decides, so it rejects the claim.
    rejected = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.project == project,
            orm.Claim.kind.in_(("relationship", "foreign_key")),
            orm.Claim.state == State.rejected.value,
            select(orm.Verdict.id)
            .where(orm.Verdict.claim == orm.Claim.id, orm.Verdict.producer_kind == "person")
            .exists(),
        )
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    return ExactFacts(
        declarations=[held for held in found if held.claim.statement.kind == "field"],
        primary_keys=[held for held in found if held.claim.statement.kind == "primary_key"],
        joins=[held for held in found if held.claim.statement.kind in {"relationship", "foreign_key"}],
        indexes=[held for held in found if held.claim.statement.kind == "index"],
        rejected_joins=read_found(rejected),
    )


def merge_facts(connection: Connection, project: str) -> MergeFacts:
    """
    What the exact merge rules read: the declarations in force of the elements that they compare, the glossary
    statements in force, the default glossary, and the rejected same-as statements and concept relations, among
    which `merge_ends` finds the merges.
    """

    def claims_of(*conditions: ColumnElement[bool]) -> list[Claim]:
        rows = connection.execute(
            select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
            .where(orm.Claim.project == project, *conditions)
            .order_by(orm.Claim.recorded, orm.Claim.id)
        )
        return [found.claim for found in read_found(rows)]

    in_force = orm.Claim.state.in_(State.in_force_values)
    return MergeFacts(
        declarations=claims_of(
            orm.Claim.kind.in_(("concept", "person", "namespace", "dataset", "field", "open_element")), in_force
        ),
        glossaries=claims_of(orm.Claim.kind == "concept_glossary", in_force),
        default_glossary=connection.execute(
            select(orm.DefaultGlossary.glossary).where(orm.DefaultGlossary.project == project)
        ).scalar_one(),
        rejected=claims_of(
            orm.Claim.kind.in_(("same_as", "concept_relation")), orm.Claim.state == State.rejected.value
        ),
    )


def inferred_gaps(connection: Connection, project: str, *conditions: ColumnElement[bool]) -> list[Claim]:
    """The inferred gaps in force of the project that meet each of `conditions`, in claim id order."""
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.project == project,
            orm.Claim.kind == "gap",
            orm.Claim.evidence_kind == "inference",
            orm.Claim.state.in_(State.in_force_values),
            *conditions,
        )
        .order_by(orm.Claim.id)
    )
    return [found.claim for found in read_found(rows)]


def inferred_gaps_about(connection: Connection, project: str, statements: Iterable[AnyStatement]) -> list[Claim]:
    """
    The inferred gaps in force of the project that mention a thing that one of the statements mentions: those that
    a gap among the statements can equal.
    """
    keys = sorted({key_of(ref) for statement in statements for ref in mentioned_by(statement)})
    mentioning = select(orm.Mention.claim).where(orm.Mention.key.in_(keys))
    return inferred_gaps(connection, project, orm.Claim.id.in_(mentioning))


def inferred_gaps_off_the_trace(connection: Connection, project: str) -> list[str]:
    """
    The ids of the inferred gaps in force of a missing derivation whose subject is no longer where a trace stops,
    by the rule of the stops of a trace (`unfed_datasets`). A dataset is such a subject while its group of merges is
    a stop. A gap that a person upheld last is kept.
    """
    gaps = inferred_gaps(connection, project, not_upheld_by_a_person(orm.Claim.id))
    datasets = sorted({dataset for gap in gaps if (dataset := stop_dataset(gap)) is not None})
    merges = read_merges(connection)
    stops = {stop.dataset: stop for stop in unfed_datasets(connection, datasets, frozenset(), merges)}
    return gaps_off_the_trace(gaps, stops, merges)


def basis_states(connection: Connection, project: str, claim_ids: Iterable[str]) -> dict[str, State]:
    """The state of each claim among `claim_ids` that the project holds and that this version recognizes."""
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state).where(
            orm.Claim.project == project, orm.Claim.id.in_(sorted(set(claim_ids)))
        )
    )
    return {found.claim.id: found.state for found in read_found(rows)}


def record_inferred_in(connection: Connection, lease: int, dataset: str, claim_ids: Iterable[str]) -> None:
    """The claims that a run of an infer task of the dataset stated, new or again."""
    rows = [{"claim": claim_id, "lease": lease, "dataset": dataset} for claim_id in sorted(set(claim_ids))]
    if rows:
        connection.execute(sqlite_insert(orm.InferredIn).on_conflict_do_nothing(), rows)


def stated_by_infer_runs(connection: Connection, dataset: str) -> list[Claim]:
    """The claims, in any state, that a run of an infer task of the dataset stated, oldest first."""
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(orm.Claim.id.in_(select(orm.InferredIn.claim).where(orm.InferredIn.dataset == dataset)))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    return [found.claim for found in read_found(rows)]


def replaced_inferences(connection: Connection, lease: int, dataset: str) -> list[str]:
    """
    The claims that the run of the lease withdraws: those of `replaceable_by_infer_run` that it did not state, and
    that the latest completed run of no other dataset stated. The latest completed run of a dataset is the lease of
    its latest done infer task. A claim that the runs of several datasets state is a fact of each of them: the run
    of one dataset that no longer states it removes only the part of that dataset.
    """
    stated = select(orm.InferredIn.claim).where(orm.InferredIn.lease == lease)
    latest_done = (
        select(func.max(orm.Task.lease))
        .where(
            orm.Task.kind == TaskKind.infer,
            orm.Task.state == TaskState.done,
            orm.Task.document == orm.InferredIn.dataset,
        )
        .scalar_subquery()
    )
    held_elsewhere = select(orm.InferredIn.claim).where(
        orm.InferredIn.dataset != dataset, orm.InferredIn.lease == latest_done
    )
    replaceable = replaceable_by_infer_run(dataset).subquery()
    return list(
        connection.scalars(
            select(replaceable.c.claim)
            .where(replaceable.c.claim.not_in(stated), replaceable.c.claim.not_in(held_elsewhere))
            .order_by(replaceable.c.claim)
        )
    )


def inferred_on_basis_in_force(connection: Connection, project: str, script: str) -> frozenset[str]:
    """
    The ids of the project's inferred claims that a script stated, in any state, whose every basis claim is in
    force. A claim with a basis out of force follows its basis, so a run neither restates nor withdraws it.
    """
    basis = orm.Claim.__table__.alias("basis")
    basis_out_of_force = (
        select(orm.RestsOn.claim)
        .join(basis, basis.c.id == orm.RestsOn.basis)
        .where(basis.c.state.not_in(State.in_force_values))
    )
    return frozenset(
        connection.scalars(
            select(orm.Claim.id).where(
                orm.Claim.project == project,
                orm.Claim.evidence_kind == "inference",
                orm.Claim.producer_kind == "script",
                orm.Claim.producer_name == script,
                orm.Claim.id.not_in(basis_out_of_force),
            )
        )
    )


def missing_containers(
    connection: Connection, project: str, producer: Script
) -> list[tuple[SystemRef | NamespaceRef | DatasetRef, Claim]]:
    """
    Each container on the key path of a declared thing of the project that no claim in force declares, with its
    witness (`build_missing_containers_select`). Only the record of each witness is read. A container whose witness
    record this version does not recognize is left out, so that the rest of the run goes on.
    """
    missing: list[tuple[SystemRef | NamespaceRef | DatasetRef, Claim]] = []
    for container, claim_id, kind, record, state in connection.execute(
        build_missing_containers_select(project, producer)
    ):
        match stored_ref(container), stored_claim(claim_id, kind, record, state):
            case SystemRef() | NamespaceRef() | DatasetRef() as ref, Found(claim=witness):
                missing.append((ref, witness))
            case SystemRef() | NamespaceRef() | DatasetRef(), UnrecognizedClaim():
                pass
            case ref, _:
                raise ValueError(f"{key_of(ref)} is not a container that a witness of {claim_id} can hold")
    return missing


def held_claim_ids(connection: Connection, claim_ids: Iterable[str]) -> frozenset[str]:
    """Ids among `claim_ids` held by the index."""
    return frozenset(connection.scalars(select(orm.Claim.id).where(orm.Claim.id.in_(sorted(claim_ids)))))


def claims_with_ids(connection: Connection, claim_ids: Iterable[str]) -> dict[str, Found]:
    """Held claims among `claim_ids`, by id."""
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state).where(
            orm.Claim.id.in_(sorted(set(claim_ids)))
        )
    )
    return {found.claim.id: found for found in read_found(rows)}


def joins_and_keys_of_fields(connection: Connection, dataset_key: str) -> list[Found]:
    """
    Joins, primary keys, foreign keys and indexes on the dataset's fields. A foreign key mentions the fields of both
    of its datasets, so it is found from either dataset.
    """
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.kind.in_(("relationship", "primary_key", "foreign_key", "index")),
            orm.Claim.id.in_(
                select(orm.Mention.claim)
                .join(orm.Thing, orm.Thing.key == orm.Mention.key)
                .where(orm.Thing.container == dataset_key, orm.Thing.kind == "field")
            ),
        )
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
    return read_found(rows)


def claims_about_select(key: str) -> Select[str, str, str, str | None]:
    return (
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .select_from(orm.Mention)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(orm.Mention.key == key)
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def claims_about(connection: Connection, key: str) -> list[Found]:
    """Every claim about one thing that this code recognizes."""
    return read_found(connection.execute(claims_about_select(key)))


def claims_citing(connection: Connection, window: Window) -> list[Found]:
    """Claims citing lines inside the window."""
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.document == window.document,
            orm.Claim.revision == window.revision,
            orm.Claim.first_line >= window.first_line,
            orm.Claim.last_line <= window.last_line,
        )
        .order_by(orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )
    return read_found(rows)


def document_claims_select(document: str) -> Select[str, str, str, str | None]:
    return (
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(orm.Claim.document == document)
        .order_by(orm.Claim.revision, orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )


def claims_of_document(connection: Connection, document: str) -> list[Found]:
    """Claims citing the document at any revision."""
    return read_found(connection.execute(document_claims_select(document)))


def unrecognized_of_document(connection: Connection, document: str) -> list[UnrecognizedClaim]:
    """The claims citing the document at any revision that this code does not recognize."""
    return read_unrecognized(connection.execute(document_claims_select(document)))


def kept_claims(connection: Connection, document: str) -> list[Found]:
    """Claims kept by the latest reading of the document."""
    latest = latest_reading(document).subquery()
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .select_from(orm.Kept)
        .join(latest, latest.c.id == orm.Kept.reading)
        .join(orm.Claim, orm.Claim.id == orm.Kept.claim)
        .order_by(orm.Claim.revision, orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )
    return read_found(rows)


def unverified_by_models(connection: Connection) -> list[Claim]:
    """Script claims skip review."""
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(
            orm.Claim.state == State.unverified,
            orm.Claim.evidence_kind == "passage",
            orm.Claim.producer_kind != "script",
        )
        .order_by(orm.Claim.document, orm.Claim.revision, orm.Claim.first_line, orm.Claim.last_line, orm.Claim.id)
    )
    return [found.claim for found in read_found(rows)]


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
    What sources write of the dataset: the claims that cite its own rendering and the inferred claims are left
    out, so that a rendering never turns an inference into a passage.
    """
    declared = select(orm.Thing.key).where(orm.Thing.key == key, orm.Thing.kind == "dataset")
    if connection.scalar(declared) is None:
        raise LookupError(f"{key} is not a declared dataset")
    written_elsewhere = orm.Claim.document.is_distinct_from(key) & (orm.Claim.evidence_kind != "inference")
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
            written_elsewhere,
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
        .where(written_elsewhere, or_(orm.Name.subject == key, orm.Name.subject.in_(fields_of_dataset)))
        .order_by(orm.Name.subject, orm.Name.name)
    ):
        names[subject].append(name)
    descriptions: defaultdict[str, list[str]] = defaultdict(list)
    for subject, description in connection.execute(
        select(orm.Description.subject, orm.Description.text)
        .join(orm.Claim, orm.Claim.id == orm.Description.claim)
        .where(
            written_elsewhere,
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
            written_elsewhere,
            or_(orm.Access.asset == key, orm.Access.asset.in_(fields_of_dataset)),
        )
        .order_by(orm.Access.process)
    ).all()
    sources = connection.execute(
        select(orm.Derivation.source, orm.Derivation.transformation, orm.Derivation.expression)
        .distinct()
        .join(orm.Claim, orm.Claim.id == orm.Derivation.claim)
        .where(orm.Derivation.target == key, written_elsewhere)
        .order_by(orm.Derivation.source, orm.Derivation.transformation, orm.Derivation.expression)
    )
    return DescribedDataset(
        key=key,
        names=tuple(dict.fromkeys(names[key])),
        descriptions=tuple(dict.fromkeys(descriptions[key])),
        writers=tuple(writers),
        sources=tuple(
            DatasetSource(
                source=source, transformation=known_or_other(Transformation, transformation), expression=expression
            )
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


def read_supports(connection: Connection, found: Iterable[Found]) -> dict[ClaimId, Support]:
    """
    By claim id, the support of each claim: its evidence with the kind of the cited revision and the person who
    says it, its verdicts in the order the atlas recorded them, and its state. An inferred claim also
    gets the support of each claim that it rests on, read from the store.
    """
    asked = {item.claim.id: item for item in found}
    held: dict[ClaimId, Found] = dict(asked)
    looked_up: set[str] = set(held)
    wanted = {rested for item in held.values() for rested in basis_of(item.claim.evidence)} - looked_up
    while wanted:
        looked_up |= wanted
        more = claims_with_ids(connection, wanted)
        held.update({ClaimId(claim_id): item for claim_id, item in more.items()})
        wanted = {rested for item in more.values() for rested in basis_of(item.claim.evidence)} - looked_up
    ids = sorted(held)
    verdicts: defaultdict[str, list[StoredVerdict]] = defaultdict(list)
    for claim_id, record in connection.execute(
        select(orm.Verdict.claim, orm.Verdict.record)
        .where(orm.Verdict.claim.in_(ids))
        .order_by(orm.Verdict.recorded, orm.Verdict.id)
    ):
        verdicts[claim_id].append(stored_verdict(claim_id, record))
    cited = select(orm.Claim.document, orm.Claim.revision).where(orm.Claim.id.in_(ids)).distinct().subquery()
    kinds = {
        DocumentRevision(document, revision): kind
        for document, revision, kind in connection.execute(
            select(orm.Document.document, orm.Document.revision, orm.Document.kind).join(
                cited, (cited.c.document == orm.Document.document) & (cited.c.revision == orm.Document.revision)
            )
        )
    }
    speakers = dict(
        connection.execute(select(orm.Speaker.claim, orm.Speaker.person).where(orm.Speaker.claim.in_(ids))).all()
    )
    standing = standings(
        found.claim
        for found in read_found(
            connection.execute(
                select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state).where(
                    orm.Claim.kind.in_(["person", "person_role", "authority"]),
                    orm.Claim.state.in_(State.in_force_values),
                )
            )
        )
    )
    supports = supports_of(
        {claim_id: HeldClaim(item.claim, item.state, tuple(verdicts[claim_id])) for claim_id, item in held.items()},
        kinds,
        speakers,
        standing,
    )
    return {claim_id: supports[claim_id] for claim_id in asked}


def read_merges(connection: Connection) -> Merges:
    """
    The merges of the store: each same-as statement in force, and each concept relation of the kind `same_as` in
    force, which merges its subject into its other, with the rejected merges that keep pairs apart.
    """
    same_as = union_all(
        select(orm.SameAs.claim, orm.SameAs.merged, orm.SameAs.kept),
        select(orm.ConceptRelation.claim, orm.ConceptRelation.subject, orm.ConceptRelation.other).where(
            orm.ConceptRelation.relation == ConceptRelationKind.same_as.value
        ),
    ).subquery()
    ends = {claim_id: (merged, kept) for claim_id, merged, kept in connection.execute(select(same_as))}
    if not ends:
        return no_merges()
    found = claims_with_ids(connection, ends)
    supports = read_supports(connection, found.values())
    keys = sorted({key for pair in ends.values() for key in pair})
    in_force = orm.Claim.state.in_(State.in_force_values)
    declared = dict(
        connection.execute(
            select(orm.Thing.key, func.min(orm.Claim.recorded))
            .join(orm.Mention, orm.Mention.key == orm.Thing.key)
            .join(orm.Claim, (orm.Claim.id == orm.Mention.claim) & (orm.Claim.kind == orm.Thing.kind))
            .where(orm.Thing.key.in_(keys), in_force)
            .group_by(orm.Thing.key)
        ).all()
    )
    elements = {
        key: MergedElement(ref=stored_ref(key), declared=datetime.fromisoformat(recorded))
        for key, recorded in declared.items()
    }
    statements = [
        MergeStatement(
            claim=ClaimId(claim_id),
            merged=merged,
            kept=kept,
            precedence=Precedence.of(supports[ClaimId(claim_id)], SourceOrder.meaning),
        )
        for claim_id, (merged, kept) in sorted(ends.items())
        if ClaimId(claim_id) in supports
    ]
    return resolve_merges(statements, elements, read_rejected_merges(connection))


def read_rejected_merges(connection: Connection) -> list[RejectedMerge]:
    """Each rejected same-as statement and concept relation of the kind `same_as`, with its latest verdict."""
    latest = (
        select(orm.Verdict.claim, func.max(orm.Verdict.recorded).label("recorded"))
        .group_by(orm.Verdict.claim)
        .subquery()
    )
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state, latest.c.recorded)
        .join(latest, latest.c.claim == orm.Claim.id)
        .where(orm.Claim.kind.in_(("same_as", "concept_relation")), orm.Claim.state == State.rejected.value)
    ).all()
    rejected_at = {claim_id: recorded for claim_id, _, _, _, recorded in rows}
    return [
        RejectedMerge(
            pair=frozenset(key_of(ref) for ref in ends),
            rejected=datetime.fromisoformat(rejected_at[found.claim.id]),
        )
        for found in read_found((claim_id, kind, record, state) for claim_id, kind, record, state, _ in rows)
        if (ends := merge_ends(found.claim.statement)) is not None
    ]


def concept_declarations(connection: Connection, keys: Iterable[str]) -> dict[str, list[DeclaredConcept]]:
    """
    The concept declaration claims in force of each of the concepts, oldest first. A claim that this code does not
    recognize is left out.
    """
    rows = connection.execute(
        select(orm.Mention.key, orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(
            orm.Mention.key.in_(sorted(set(keys))),
            orm.Claim.kind == "concept",
            orm.Claim.state.in_(State.in_force_values),
        )
        .order_by(orm.Mention.key, orm.Claim.recorded, orm.Claim.id)
    )
    declared: defaultdict[str, list[DeclaredConcept]] = defaultdict(list)
    for key, claim_id, kind, record, state in rows:
        match stored_claim(claim_id, kind, record, state):
            case Found(claim=Claim(statement=ConceptDeclaration(definition=definition), recorded=recorded)):
                declared[key].append(DeclaredConcept(ClaimId(claim_id), recorded, definition))
            case Found():
                raise ValueError(f"the claim {claim_id} of the kind concept holds no concept declaration")
            case UnrecognizedClaim():
                continue
            case _ as unreachable:
                assert_never(unreachable)
    return dict(declared)


def concept_relations_naming(connection: Connection, keys: Iterable[str]) -> list[HeldRelation]:
    """The concept relations in force that name one of the concepts, each with its claim and the keys of its ends."""
    wanted = sorted(set(keys))
    return [
        HeldRelation(claim_id, subject, other)
        for claim_id, subject, other in connection.execute(
            select(orm.ConceptRelation.claim, orm.ConceptRelation.subject, orm.ConceptRelation.other)
            .where(or_(orm.ConceptRelation.subject.in_(wanted), orm.ConceptRelation.other.in_(wanted)))
            .order_by(orm.ConceptRelation.claim)
        )
    ]


def person_rejected_relations(connection: Connection, keys: Iterable[str]) -> list[RejectedRelation]:
    """
    The concept relation and same-as claims that name one of the concepts, are rejected, and whose latest verdict
    among the verdicts of persons is a rejection: by recorded time, then id, as the state rule orders verdicts. A
    verdict of an agent or a script is not read. A claim that this code does not recognize is left out.
    """
    latest = (
        select(
            orm.Verdict.claim,
            orm.Verdict.outcome,
            func.row_number()
            .over(partition_by=orm.Verdict.claim, order_by=(orm.Verdict.recorded.desc(), orm.Verdict.id.desc()))
            .label("rank"),
        )
        .where(orm.Verdict.producer_kind == "person")
        .subquery()
    )
    rows = connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .distinct()
        .join(orm.Mention, orm.Mention.claim == orm.Claim.id)
        .join(latest, latest.c.claim == orm.Claim.id)
        .where(
            orm.Mention.key.in_(sorted(set(keys))),
            orm.Claim.kind.in_(("concept_relation", "same_as")),
            orm.Claim.state == State.rejected.value,
            latest.c.rank == 1,
            latest.c.outcome == "rejected",
        )
        .order_by(orm.Claim.id)
    )
    rejected: list[RejectedRelation] = []
    for found in read_found(rows):
        match found.claim.statement:
            case ConceptRelation() | SameAs() as statement:
                rejected.append(RejectedRelation(found.claim.id, found.claim.recorded, statement))
            case _:
                raise ValueError(f"the claim {found.claim.id} holds no concept relation and no same-as statement")
    return rejected


def claim_counts(connection: Connection) -> dict[State, int]:
    """Claim count per state, every state present."""
    counted = dict(connection.execute(select(orm.Claim.state, func.count()).group_by(orm.Claim.state)).all())
    return {state: counted.get(state.value, 0) for state in State}


def query_read_only(
    connection: Connection, sql: str, parameters: Mapping[str, SqlParameter], row_limit: int
) -> QueryResult:
    """Run agent SQL. Bound params only."""
    help_line = (
        "Put each value in parameters and name it in the statement as :name, as in "
        '`select kind from thing where key = :key` with parameters {"key": "dataset:shop/crm/customer"}.'
    )
    if "'" in sql:
        # Check names outside quotes only.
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
        # An unread result holds the read transaction open.
        result.close()
    return QueryResult(
        columns=columns, rows=tuple(tuple(row) for row in rows[:row_limit]), truncated=len(rows) > row_limit
    )


def index_tables() -> list[TableDescription]:
    """Agent-readable tables."""
    return orm.describe_tables([*orm.readable_tables(), orm.rule_in_scope])
