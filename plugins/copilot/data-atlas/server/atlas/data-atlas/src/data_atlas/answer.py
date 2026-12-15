from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path

import pyoxigraph as ox
from pydantic import BaseModel, ConfigDict, Field
from rdflib import BNode, URIRef
from rdflib.namespace import DCTERMS, PROV, RDF, RDFS, SKOS

from data_atlas import export
from data_atlas.changes import kind_of, same_source, statements_from
from data_atlas.links import link_predicates, names, one_line
from data_atlas.questions import (
    ask,
    conflict_open,
    gather,
    is_open,
    is_question,
    kinds_of,
    lost_ask,
    open_for,
    open_targets,
    plain_ask,
    rejected_state,
    resolved_state,
    state_of,
)
from data_atlas.settings import Authority, load
from data_atlas.sources import person_iri, snapshot_key
from data_atlas.store import Node, Term, Workspace, default, from_ox, node_to_ox
from data_atlas.terms import adms_status, atlas, cr, kind, oa, reason, skill
from data_atlas.terms import part as profile_part


class Plain(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)


class Source(Plain):
    source: str | None = None
    quote: str | None = None
    who: str | None = None
    at: str | None = None
    when: str | None = None
    chains: list[list[str]] = []
    primary: str | None = None
    copies: list[str] = []
    loop: bool = False
    skill: bool = False
    inputs: list[str] = []


class Dispute(Plain):
    who: str | None = None
    when: str | None = None
    why: str | None = None
    of: str | None = None


class Related(Plain):
    value: str
    sources: list[Source] = []


class Meaning(Plain):
    value: str
    sources: list[Source] = []
    unsettled: bool = False
    groups: list[str] = []
    related: list[Related] = []
    lineage: list[str] = []
    notes: list[Related] = []
    disputes: list[Dispute] = []


class Code(Plain):
    code: str
    value: str
    sources: list[Source] = []
    unsettled: bool = False


class Place(Plain):
    path: list[str]


class Link(Plain):
    value: str | None
    sources: list[Source] = []
    disputes: list[Dispute] = []


class Step(Plain):
    value: str | None
    inputs: list[str] = []
    via: str | None = None
    description: str | None = None
    logic: str | None = None
    sources: list[Source] = []
    lost_input: bool = False
    held: bool = False
    proposed: bool = False
    unnamed: list[str] = []


class Rule(Plain):
    field: str | None
    value: str | None = None
    key: bool = False
    sources: list[Source] = []


class Era(Plain):
    value: str
    begin: str | None = Field(default=None, serialization_alias="from")
    until: str | None = None
    sources: list[Source] = []


class Part(Plain):
    part: str
    value: str | None
    sources: list[Source] = []


type Row = Meaning | Code | Place | Link | Step | Rule | Era | Part | Dispute | dict[str, str | None]


class Group(Plain):
    subject: str
    rows: list[Row]
    missing: list[str] = []
    questions: list[str] = []
    text: str = ""


class Answer(Plain):
    subject: str
    view: str
    policy: list[str]
    rows: list[Row]
    missing: list[str] = []
    questions: list[str] = []
    notes: list[Related] = []
    groups: list[Group] = []
    text: str = ""


type Binding = dict[str, Term]
type Fact = tuple[Node, Node, str]


def located(workspace: Workspace, folder: str, name: str) -> Path:
    found = [
        path
        for root in (workspace.root, Path(__file__).parent)
        if (path := root / folder / f"{name}.rq").is_file() and path.resolve().parent == (root / folder).resolve()
    ]
    match found:
        case []:
            raise ValueError(f"{folder}/{name}")
        case _:
            return found[0]


def head() -> str:
    return "".join(f"PREFIX {prefix}: <{iri}>\n" for prefix, iri in export.prefixes().items())


def query(workspace: Workspace, view: str, nodes: Iterable[Node] = (), folder: str = "views") -> list[Binding]:
    body = located(workspace, folder, view).read_text()
    found = workspace.store.query(head() + body.replace("NODES", " ".join(str(node_to_ox(node)) for node in nodes)))
    match found:
        case ox.QuerySolutions():
            names = [variable.value for variable in found.variables]
            return [{name: from_ox(term) for name in names if (term := row[name]) is not None} for row in found]
        case _:
            return []


def node(binding: Binding, name: str) -> Node | None:
    match binding.get(name):
        case URIRef() as found:
            return found
        case _:
            return None


def text(binding: Binding, name: str) -> str | None:
    match binding.get(name):
        case None:
            return None
        case found:
            return str(found)


def moment(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def unique[T](items: Iterable[T]) -> list[T]:
    return list(dict.fromkeys(items))


class Reader:
    def __init__(self, workspace: Workspace, as_of: datetime | None, authority: Sequence[Authority] = ()) -> None:
        self.workspace = workspace
        self.authority = list(authority)
        self.as_of = as_of if as_of is None or as_of.tzinfo else as_of.replace(tzinfo=UTC)
        self.found_steps: dict[str, list[tuple[Node, Node, Node, str | None]]] = {}
        self.candidates: dict[Node, str] = {}

    def objects(self, subject: Node, predicate: URIRef) -> list[Term]:
        return sorted((o for _, _, o, _ in self.workspace.quads(subject, predicate, None, default())), key=str)

    def first(self, subject: Node, predicate: URIRef) -> str | None:
        found = self.objects(subject, predicate)
        return str(found[0]) if found else None

    @cached_property
    def labels(self) -> dict[Node, list[str]]:
        found: dict[Node, list[str]] = {}
        for row in query(self.workspace, "labels"):
            match node(row, "node"), text(row, "label"):
                case URIRef() as subject, str() as label:
                    found.setdefault(subject, []).append(label)
                case _:
                    pass
        return {subject: sorted(set(labels)) for subject, labels in found.items()}

    def nodes(self, name: str) -> list[Node]:
        wanted = name.strip().casefold()
        return sorted(
            (subject for subject, labels in self.labels.items() if any(label.casefold() == wanted for label in labels)),
            key=str,
        )

    def identifier(self, subject: Node) -> str | None:
        found = sorted(str(o) for _, _, o, _ in self.workspace.quads(subject, DCTERMS.identifier, None, None))
        return found[0] if found else None

    def label(self, subject: Node) -> str | None:
        labels = self.labels.get(subject, [])
        match labels, self.identifier(subject):
            case [first, *_], _:
                return first
            case [], str() as identifier:
                return identifier
            case _:
                return None

    def name(self, subject: Node) -> str | None:
        match self.identifier(subject):
            case str() as identifier:
                return identifier
            case None:
                return self.qualified(subject)

    def holders(self, subject: Node) -> list[Node]:
        return unique(
            holder
            for predicate in (cr().field, DCTERMS.hasPart)
            for holder, _, _, statement in self.workspace.quads(None, predicate, subject, None)
            if isinstance(holder, URIRef) and self.current(statement)
        )

    def qualified(self, subject: Node) -> str | None:
        match self.label(subject), [found for holder in self.holders(subject) if (found := self.label(holder))]:
            case str() as label, [*tables] if tables:
                return " | ".join(label if label.startswith(f"{table}.") else f"{table}.{label}" for table in tables)
            case label, _:
                return label

    def activities(self, out: Node, statement: Node) -> list[Node]:
        made = [o for _, _, o, _ in self.workspace.quads(out, PROV.wasGeneratedBy, None, statement)]
        derived = [
            activity
            for _, _, qualified, _ in self.workspace.quads(out, PROV.qualifiedDerivation, None, statement)
            if isinstance(qualified, URIRef)
            for _, _, activity, _ in self.workspace.quads(qualified, PROV.hadActivity, None, statement)
        ]
        return unique(activity for activity in [*made, *derived] if isinstance(activity, URIRef))

    def plan(self, activity: Node) -> str | None:
        return min(
            (
                str(value)
                for _, _, association, _ in self.workspace.quads(activity, PROV.qualifiedAssociation, None, None)
                if isinstance(association, URIRef)
                for _, _, plan, _ in self.workspace.quads(association, PROV.hadPlan, None, None)
                if isinstance(plan, URIRef)
                for predicate in (PROV.value, DCTERMS.description)
                for _, _, value, statement in self.workspace.quads(plan, predicate, None, None)
                if self.current(statement)
            ),
            default=None,
        )

    def described(self, subject: Node) -> str | None:
        return min(
            (
                str(o)
                for _, _, o, statement in self.workspace.quads(subject, DCTERMS.description, None, None)
                if self.current(statement)
            ),
            default=None,
        )

    def generated(self, statement: Node) -> str | None:
        return self.first(statement, PROV.generatedAtTime)

    def dated(self, version: Node) -> str | None:
        return min(
            (str(o) for _, _, o, _ in self.workspace.quads(version, PROV.generatedAtTime, None, None)), default=None
        )

    def ended(self, statement: Node) -> bool:
        return bool(self.objects(statement, PROV.wasInvalidatedBy))

    def current(self, statement: Node) -> bool:
        match self.as_of, self.generated(statement), self.first(statement, PROV.invalidatedAtTime):
            case _, _, _ if kind_of(statement) != "statement":
                return False
            case None, _, _:
                return not self.ended(statement)
            case datetime() as when, begin, until:
                started = begin is None or moment(begin) <= when
                return started and (until is None or moment(until) > when)

    def evidence(self, statement: Node) -> list[tuple[Node, str]]:
        return [
            (version, str(exact))
            for resource in self.objects(statement, PROV.wasDerivedFrom)
            if isinstance(resource, URIRef)
            for version in self.objects(resource, oa().hasSource)
            if isinstance(version, URIRef)
            for selector in self.objects(resource, oa().hasSelector)
            if isinstance(selector, URIRef)
            for exact in self.objects(selector, oa().exact)
        ]

    def text_of(self, version: Node) -> str | None:
        return self.workspace.snapshot(snapshot_key(str(version))) if isinstance(version, URIRef) else None

    def unnamed(self, statement: Node, ends: list[Node]) -> list[str]:
        quotes = [quote for _, quote in self.evidence(statement)]
        return unique(
            self.qualified(end) or label
            for end in ends
            if (label := self.label(end)) is not None and not names(quotes, label)
        )

    def position(self, statement: Node, version: Node) -> str | None:
        found = sorted(
            str(value).removeprefix("t=")
            for resource in self.objects(statement, PROV.wasDerivedFrom)
            if isinstance(resource, URIRef) and version in self.objects(resource, oa().hasSource)
            for selector in self.objects(resource, oa().hasSelector)
            if isinstance(selector, URIRef) and oa().FragmentSelector in self.objects(selector, RDF.type)
            for value in self.objects(selector, RDF.value)
        )
        return found[0] if found else None

    def agents(self, subject: Node) -> list[Node]:
        return [agent for agent in self.objects(subject, PROV.wasAttributedTo) if isinstance(agent, URIRef)]

    def broader(self, concepts: list[Node]) -> list[Node]:
        found = list(concepts)
        for concept in found:
            found.extend(
                upper
                for _, _, upper, statement in self.workspace.quads(concept, SKOS.broader, None, None)
                if isinstance(upper, URIRef | BNode) and upper not in found and self.current(statement)
            )
        return found

    def topics(self, subject: Node) -> set[str]:
        concepts = self.broader(
            [
                concept
                for _, _, concept, statement in self.workspace.quads(subject, DCTERMS.subject, None, None)
                if isinstance(concept, URIRef | BNode)
                and self.current(statement)
                and self.counts(statement, subject, concept)
            ]
        )
        return {
            *(str(concept) for concept in concepts if isinstance(concept, URIRef)),
            *(
                str(label)
                for concept in concepts
                for _, _, label, statement in self.workspace.quads(concept, SKOS.prefLabel, None, None)
                if self.current(statement)
            ),
        }

    @cached_property
    def proposals_count(self) -> bool:
        return load(self.workspace).proposed_topics == "count"

    def answers(self, statement: Node) -> set[URIRef]:
        return {
            state
            for annotation, _, _, _ in self.workspace.quads(None, oa().hasTarget, statement, None)
            if is_question(self.workspace, annotation) and (state := state_of(self.workspace, annotation)) is not None
        }

    def withdrawn(self, statement: Node) -> bool:
        return any(
            not self.objects(activity, PROV.generated)
            for activity in self.objects(statement, PROV.wasInvalidatedBy)
            if isinstance(activity, URIRef)
        )

    def tag(self, statement: Node, subject: Node, concept: Node, predicate: URIRef = DCTERMS.subject) -> str:
        if not self.by_skill(statement):
            return "person"
        answered = self.answers(statement)
        refused = any(
            self.by_skill(other) and (self.withdrawn(other) or rejected_state() in self.answers(other))
            for _, _, _, other in self.workspace.quads(subject, predicate, concept, None)
        )
        match refused or rejected_state() in answered, resolved_state() in answered:
            case True, _:
                return "rejected"
            case False, True:
                return "confirmed"
            case _:
                return "proposed"

    def counts(self, statement: Node, subject: Node, concept: Node) -> bool:
        match self.tag(statement, subject, concept):
            case "person" | "confirmed":
                return True
            case "proposed":
                return self.proposals_count
            case _:
                return False

    def proposals(self) -> dict[Node, list[Node]]:
        found: dict[Node, list[Node]] = {}
        for subject, _, concept, statement in self.workspace.quads(None, DCTERMS.subject, None, None):
            if (
                isinstance(concept, URIRef | BNode)
                and not self.workspace.quads(subject, oa().motivatedBy, None, None)
                and self.current(statement)
                and self.tag(statement, subject, concept) == "proposed"
                and not any(
                    is_question(self.workspace, annotation)
                    for annotation, _, _, _ in self.workspace.quads(None, oa().hasTarget, statement, None)
                )
            ):
                found.setdefault(concept, []).append(statement)
        return {concept: sorted(set(statements), key=str) for concept, statements in found.items()}

    def asked(self, statement: Node) -> bool:
        return any(
            is_question(self.workspace, annotation)
            for annotation, _, _, _ in self.workspace.quads(None, oa().hasTarget, statement, None)
        )

    def meaning(self, subject: Node) -> bool:
        return bool(self.workspace.quads(subject, RDF.type, SKOS.Concept, None))

    def ties(self) -> list[Node]:
        return sorted(
            {
                statement
                for meaning, _, held, statement in self.workspace.quads(None, PROV.wasDerivedFrom, None, None)
                if statement != default()
                and isinstance(held, URIRef | BNode)
                and self.meaning(meaning)
                and self.current(statement)
                and self.tag(statement, meaning, held, PROV.wasDerivedFrom) == "proposed"
                and not self.asked(statement)
            },
            key=str,
        )

    def trusted(self, subject: Node) -> list[str]:
        topics: set[str] = self.topics(subject) if self.authority else set()
        return unique(person for rule in self.authority if rule.topic in topics for person in rule.people)

    def standing(self, statement: Node, order: list[str]) -> int:
        versions = [version for version, _ in self.evidence(statement)]
        agents = [
            agent
            for found in [statement, *versions]
            for _, _, agent, _ in self.workspace.quads(found, PROV.wasAttributedTo, None, None)
            if isinstance(agent, URIRef) and agent != skill()
        ]
        names = [{str(agent), *(label.casefold() for label in self.labels.get(agent, []))} for agent in agents]
        return max(
            (
                len(order) - index
                for index, person in enumerate(order)
                for keys in names
                if {person, person.casefold(), str(person_iri(person))} & keys
            ),
            default=0,
        )

    def people(self, statement: Node) -> list[str]:
        return self.named(statement) or self.speakers(statement)

    def named(self, statement: Node) -> list[str]:
        versions = [version for version, _ in self.evidence(statement)]
        agents = [
            *self.agents(statement),
            *(
                agent
                for version in versions
                for _, _, agent, _ in self.workspace.quads(version, PROV.wasAttributedTo, None, None)
                if isinstance(agent, URIRef)
            ),
        ]
        return unique(label for agent in agents if agent != skill() and (label := self.agent_label(agent)) is not None)

    def steps(self, view: str) -> list[tuple[Node, Node, Node, str | None]]:
        return self.found_steps.setdefault(view, steps(self, view))

    def agent_label(self, agent: Node) -> str | None:
        return self.label(agent) or self.first(agent, RDFS.label)

    def speakers(self, statement: Node) -> list[str]:
        quotes = set(self.evidence(statement))
        return unique(
            label
            for version, _ in quotes
            for resource, _, _, _ in self.workspace.quads(None, oa().hasSource, version, default())
            for other, _, _, _ in self.workspace.quads(None, PROV.wasDerivedFrom, resource, default())
            if other != statement and quotes & set(self.evidence(other)) and self.current(other)
            for agent in self.agents(other)
            if agent != skill() and (label := self.agent_label(agent)) is not None
        )

    def by_skill(self, statement: Node) -> bool:
        return skill() in self.agents(statement)

    def inputs(self, statement: Node) -> list[Node]:
        return [
            found
            for found in self.objects(statement, PROV.wasDerivedFrom)
            if isinstance(found, URIRef) and kind_of(found) == "statement"
        ]

    def refs(self, statement: Node, predicate: URIRef) -> list[Node]:
        return [found for found in self.objects(statement, predicate) if isinstance(found, URIRef)]

    def unresolved(self, statement: Node) -> bool:
        return atlas()["statement-state/unresolved"] in self.objects(statement, adms_status())

    def about(self, subject: Node) -> list[Node]:
        graphs = {g for _, _, _, g in self.workspace.quads(subject, None, None, None) if g != default()}
        return sorted((graph for graph in graphs if self.current(graph)), key=str)

    def from_source(self, source: Node) -> list[Node]:
        match kind_of(source), source:
            case "version", URIRef():
                return sorted(statements_from(self.workspace, same_source(self.workspace, source)), key=str)
            case _:
                return []

    def walk(self, source: Node, subject: Node, visited: frozenset[str]) -> list[tuple[list[str], bool]]:
        name = self.name(source) or ""
        if name in visited:
            return [([name], True)]
        quoted = [
            further
            for statement in self.from_source(source)
            if self.current(statement) and statement in self.about(subject)
            for further in self.refs(statement, PROV.wasQuotedFrom)
        ]
        match unique(quoted):
            case []:
                return [([name], False)]
            case found:
                return [
                    ([name, *rest], loop)
                    for further in found
                    for rest, loop in self.walk(further, subject, visited | {name})
                ]

    def chains(self, statement: Node, subject: Node) -> list[tuple[list[str], bool]]:
        own = frozenset(name for version, _ in self.evidence(statement) if (name := self.name(version)) is not None)
        return [
            found for source in self.refs(statement, PROV.wasQuotedFrom) for found in self.walk(source, subject, own)
        ]

    def unread(self, statement: Node) -> list[str]:
        sources = self.refs(statement, PROV.wasQuotedFrom) + self.refs(statement, PROV.hadPrimarySource)
        return unique(name for source in sources if kind_of(source) != "version" and (name := self.name(source)))

    @cached_property
    def copies(self) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for row in query(self.workspace, "impact"):
            match node(row, "out"), node(row, "in"), node(row, "statement"):
                case URIRef() as copy, URIRef() as original, URIRef() as statement if self.current(statement):
                    match self.identifier(copy), self.identifier(original):
                        case str() as copied, str() as kept if copied != kept:
                            found.setdefault(kept, []).append(copied)
                        case _:
                            pass
                case _:
                    pass
        return found

    def entries(self, statement: Node, subject: Node) -> list[Source]:
        chains = self.chains(statement, subject)
        loop = any(looped for _, looped in chains)
        primary = (
            None if loop else next((self.name(found) for found in self.refs(statement, PROV.hadPrimarySource)), None)
        )
        people = self.people(statement)
        when = self.generated(statement) or next(
            (stamp for version, _ in self.evidence(statement) if (stamp := self.dated(version))), None
        )
        base = Source(
            who=people[0] if people else None,
            when=when,
            chains=[path for path, _ in chains],
            primary=primary,
            loop=loop,
        )
        quotes = [quote for found in self.inputs(statement) for _, quote in self.evidence(found)]
        base = base.model_copy(update={"skill": self.by_skill(statement), "inputs": quotes})
        match self.evidence(statement):
            case []:
                return [base]
            case found:
                return [
                    base.model_copy(
                        update={
                            "source": identifier,
                            "quote": quote,
                            "at": self.position(statement, version),
                            "copies": self.copies.get(identifier or "", []),
                        }
                    )
                    for version, quote in found
                    for identifier in [self.identifier(version)]
                ]

    def lost(self, statement: Node) -> bool:
        return self.by_skill(statement) and any(self.ended(found) for found in self.inputs(statement))

    @cached_property
    def assessments(self) -> list[Binding]:
        return [
            row
            for row in query(self.workspace, "disputes")
            if (graph := node(row, "statement")) and self.current(graph)
        ]

    def disputes(self, targets: list[Node]) -> list[Dispute]:
        reasons = {node(row, "annotation"): text(row, "why") for row in self.assessments}
        reached = set(targets)
        found: list[Dispute] = []
        pending = list(self.assessments)
        while True:
            fresh = [row for row in pending if node(row, "target") in reached]
            if not fresh:
                return found
            for row in fresh:
                pending.remove(row)
                annotation, target, graph = node(row, "annotation"), node(row, "target"), node(row, "statement")
                reached |= {annotation} if annotation is not None else set()
                creator = node(row, "creator")
                who = self.label(creator) if creator is not None else None
                people = self.people(graph) if graph is not None else []
                found.append(
                    Dispute(
                        who=who or (people[0] if people else None),
                        when=text(row, "created") or (self.generated(graph) if graph is not None else None),
                        why=text(row, "why"),
                        of=reasons.get(target),
                    )
                )

    def covers(self, subject: Node | None, covered: Sequence[Node]) -> bool:
        names = {label.casefold() for found in covered for label in self.labels.get(found, [])}
        return subject is not None and (
            subject in covered or any(label.casefold() in names for label in self.labels.get(subject, []))
        )

    def open_questions(
        self, subjects: list[Node], covered: Sequence[Node] = (), *, by_name: bool = True, more: bool = True
    ) -> list[str]:
        statements = {statement for subject in subjects for statement in self.about(subject)}
        names: set[str] = {
            label.casefold() for subject in subjects if by_name for label in self.labels.get(subject, [])
        }
        found: dict[Node, Node | None] = {}
        for row in query(self.workspace, "questions"):
            annotation, subject, target = node(row, "annotation"), node(row, "subject"), node(row, "target")
            if annotation is None or not is_open(self.workspace, annotation):
                continue
            named = subject is not None and (
                subject in subjects or any(label.casefold() in names for label in self.labels.get(subject, []))
            )
            if not (named or target in statements):
                continue
            reason = text(row, "reason")
            if reason == str(atlas()["question-reason/conflict"]) and self.covers(subject, covered):
                continue
            found.setdefault(annotation, subject)
        return unique(ask for annotation, subject in found.items() for ask in self.asks(annotation, subject, more=more))

    def statement_names(self, statement: Node) -> list[str]:
        inside = [(s, p, o) for s, p, o, _ in self.workspace.quads(None, None, None, statement)]
        linked = unique(s for s, p, _ in inside if p in link_predicates())
        held = {o: s for s, p, o in inside if p in (cr().field, DCTERMS.hasPart)}
        return unique(
            name
            for subject in linked or unique(s for s, _, _ in inside if s not in held.values())
            if (name := self.within(subject, held.get(subject)) if subject in held else self.qualified(subject))
            is not None
        )

    def within(self, subject: Node, holder: Node | None) -> str | None:
        match self.label(subject), self.label(holder) if holder is not None else None:
            case str() as label, str() as table:
                return f"{table}.{label}"
            case label, _:
                return label

    def lost_names(self, annotation: Node) -> tuple[str, str]:
        graphs = unique(graph for _, _, _, graph in self.workspace.quads(annotation, oa().hasTarget, None, None))
        made = [
            o for _, _, o, _ in self.workspace.quads(annotation, oa().hasTarget, None, None) if isinstance(o, URIRef)
        ]
        gone = [
            o
            for graph in graphs
            for _, _, o, _ in self.workspace.quads(graph, PROV.wasDerivedFrom, None, default())
            if isinstance(o, URIRef)
        ]
        return (
            ", ".join(unique(name for found in made for name in self.statement_names(found))),
            ", ".join(unique(name for found in gone for name in self.statement_names(found))),
        )

    def asks(self, annotation: Node, subject: Node | None, *, more: bool = True) -> list[str]:
        body = next((str(o) for _, _, o, _ in self.workspace.quads(annotation, oa().bodyValue, None, None)), None)
        name = (self.name(subject) if subject is not None else None) or ""
        kinds, _ = kinds_of(self.workspace, annotation)
        extra = self.candidates.get(subject, "") if subject is not None and more else ""
        targets: list[Node] = [
            target
            for _, _, target, _ in self.workspace.quads(annotation, oa().hasTarget, None, None)
            if isinstance(target, URIRef)
        ]
        return (
            [body]
            if body is not None
            else [
                held(tied(self, targets))
                if kind == "tie"
                else lost_ask(*self.lost_names(annotation))
                if kind == "lost-input"
                else plain_ask(kind, name) + extra
                for kind in kinds
            ]
        )


def compared(workspace: Workspace, name: str) -> Callable[[Node], bool]:
    body = located(workspace, "policy", name).read_text()

    def holds(statement: Node) -> bool:
        match workspace.store.query(head() + body.replace("STATEMENT", str(node_to_ox(statement)))):
            case ox.QueryBoolean() as found:
                return bool(found)
            case _:
                return False

    return holds


def ranker(workspace: Workspace, policy: list[str]) -> Callable[[list[Node]], tuple[int, ...]]:
    tests = [compared(workspace, name) for name in policy]

    def rank(statements: list[Node]) -> tuple[int, ...]:
        return max(
            (tuple(int(test(statement)) for test in tests) for statement in statements),
            default=tuple(0 for _ in tests),
        )

    return rank


def ordering(reader: Reader, policy: list[str]) -> Callable[[Node, list[Node]], tuple[int, ...]]:
    rank = ranker(reader.workspace, policy)

    def order(subject: Node, statements: list[Node]) -> tuple[int, ...]:
        trusted = reader.trusted(subject)
        return (max((reader.standing(statement, trusted) for statement in statements), default=0), *rank(statements))

    return order


def without_copies(sources: list[Source]) -> list[Source]:
    copied = {copy for source in sources for copy in source.copies}
    return [source for source in sources if source.source not in copied or not source.source]


def settle[R: (Meaning, Code)](
    reader: Reader, rows: list[tuple[Node, R, bool, list[Node]]], policy: list[str], subject: str
) -> tuple[list[R], dict[Node, str]]:
    rank = ordering(reader, policy)
    ranks = {id(row): rank(key, statements) for key, row, _, statements in rows}
    ranked = sorted(rows, key=lambda item: ranks[id(item[1])], reverse=True)
    questions: dict[Node, str] = {}
    for group in unique(key for key, _, _, _ in ranked):
        members = [(row, doubt, statements) for key, row, doubt, statements in ranked if key == group]
        disagree = len({row.value for row, _, _ in members}) > 1
        if disagree:
            ask(
                reader.workspace,
                group,
                [statement for _, _, statements in members for statement in statements],
                (reason("conflict"),),
            )
        open_conflict = disagree and conflict_open(reader.workspace, group)
        doubted = [statement for _, doubt, statements in members if doubt for statement in statements]
        if doubted and not open_conflict and open_for(reader.workspace, group) is None:
            ask(reader.workspace, group, doubted, (reason("unresolved"),))
        asked = open_targets(reader.workspace)
        held = open_for(reader.workspace, group) is not None
        for row, doubt, statements in members:
            row.unsettled = open_conflict or (doubt and held) or any(statement in asked for statement in statements)
        if open_conflict:
            questions[group] = f"{subject}: " + " | ".join(
                unique(
                    f"{row.value} ({said})" if (said := said_by(row.sources)) else row.value for row, _, _ in members
                )
            )
    return [row for _, row, _, _ in ranked], questions


def speaker(source: Source) -> str | None:
    match source.who or source.source, source.at:
        case str() as name, str() as at:
            return f"{name} at {at}"
        case name, _:
            return name


def said_by(sources: list[Source]) -> str:
    return ", ".join(unique(name for source in sources if (name := speaker(source))))


def facts_of(reader: Reader, view: str, subjects: list[Node]) -> list[tuple[Node, Node, str]]:
    return sorted(
        (
            (found, statement, value)
            for row in query(reader.workspace, view, subjects)
            if (found := node(row, "node")) is not None
            and (statement := node(row, "statement")) is not None
            and (value := text(row, "value")) is not None
            and reader.current(statement)
        ),
        key=lambda fact: (str(fact[0]), fact[2], str(fact[1])),
    )


def notes(reader: Reader, facts: list[tuple[Node, Node, str]], found: Node) -> list[Related]:
    return [
        Related(
            value=value,
            sources=without_copies(
                [
                    entry
                    for other, statement, said in facts
                    if (other, said) == (found, value)
                    for entry in reader.entries(statement, found)
                ]
            ),
        )
        for value in unique(said for other, _, said in facts if other == found)
    ]


def meaning(
    reader: Reader, subjects: list[Node], policy: list[str], subject: str
) -> tuple[list[Row], dict[Node, str], list[Related]]:
    facts = facts_of(reader, "meaning", subjects)
    context = facts_of(reader, "notes", subjects)
    keys = unique((found, value) for found, _, value in facts)
    rows = [
        (
            found,
            Meaning(
                value=value,
                sources=without_copies(
                    [
                        entry
                        for other, statement, said in facts
                        if (other, said) == (found, value)
                        for entry in reader.entries(statement, found)
                    ]
                ),
                groups=groups(reader, found),
                related=related(reader, found),
                lineage=lineage(reader, found),
                notes=notes(reader, context, found),
                disputes=reader.disputes([s for other, s, said in facts if (other, said) == (found, value)]),
            ),
            any(reader.unresolved(statement) for other, statement, said in facts if (other, said) == (found, value)),
            [statement for other, statement, said in facts if (other, said) == (found, value)],
        )
        for found, value in keys
    ]
    settled, questions = settle(reader, rows, policy, subject)
    defined = {found for found, _, _ in facts}
    loose = [
        note
        for found in unique(found for found, _, _ in context if found not in defined)
        for note in notes(reader, context, found)
    ]
    return [*settled], questions, loose


def groups(reader: Reader, subject: Node) -> list[str]:
    return unique(
        label
        for _, _, scheme, statement in reader.workspace.quads(subject, SKOS.inScheme, None, None)
        if isinstance(scheme, URIRef) and reader.current(statement) and (label := reader.label(scheme)) is not None
    )


def related(reader: Reader, subject: Node) -> list[Related]:
    links = [
        (other, statement)
        for row in query(reader.workspace, "links", [subject])
        if (other := node(row, "other")) is not None
        and (statement := node(row, "statement")) is not None
        and reader.current(statement)
    ]
    return [
        Related(value=value, sources=reader.entries(statement, subject))
        for other, statement in links
        for value in said(reader, other)
    ]


def said(reader: Reader, subject: Node) -> list[str]:
    return unique(
        value
        for row in query(reader.workspace, "meaning", [subject])
        if (value := text(row, "value")) is not None
        and (statement := node(row, "statement")) is not None
        and reader.current(statement)
    )


def code(reader: Reader, subjects: list[Node], policy: list[str], subject: str) -> tuple[list[Row], dict[Node, str]]:
    facts = sorted(
        {
            (found, statement, notation, value)
            for row in query(reader.workspace, "code", subjects)
            if (found := node(row, "node")) is not None
            and (statement := node(row, "statement")) is not None
            and (notation := text(row, "code")) is not None
            and (value := text(row, "value")) is not None
            and reader.current(statement)
        },
        key=lambda fact: (fact[2], fact[3], str(fact[0]), str(fact[1])),
    )
    keys = unique((found, notation, value) for found, _, notation, value in facts)
    rows = [
        (
            found,
            Code(
                code=notation,
                value=value,
                sources=without_copies(
                    [
                        entry
                        for other, statement, said_code, said in facts
                        if (other, said_code, said) == (found, notation, value)
                        for entry in reader.entries(statement, found)
                    ]
                ),
            ),
            False,
            [
                statement
                for other, statement, said_code, said in facts
                if (other, said_code, said) == (found, notation, value)
            ],
        )
        for found, notation, value in keys
    ]
    settled, questions = settle(reader, rows, policy, subject)
    ordered: list[Code] = sorted(settled, key=lambda row: row.code)
    result: list[Row] = [*ordered]
    return result, questions


def edges(reader: Reader) -> list[tuple[Node, Node]]:
    return unique(
        (parent, child)
        for row in query(reader.workspace, "location")
        if (parent := node(row, "parent")) is not None
        and (child := node(row, "child")) is not None
        and (statement := node(row, "statement")) is not None
        and reader.current(statement)
    )


def upward(links: list[tuple[Node, Node]], subject: Node, seen: frozenset[Node]) -> list[list[Node]]:
    parents = [parent for parent, child in links if child == subject and parent not in seen]
    match parents:
        case []:
            return [[subject]]
        case found:
            return [[*path, subject] for parent in found for path in upward(links, parent, seen | {subject})]


def downward(links: list[tuple[Node, Node]], subject: Node, seen: frozenset[Node]) -> list[list[Node]]:
    children = [child for parent, child in links if parent == subject and child not in seen]
    match children:
        case []:
            return [[subject]]
        case found:
            return [[subject, *path] for child in found for path in downward(links, child, seen | {subject})]


def location(reader: Reader, subjects: list[Node]) -> list[Row]:
    links = edges(reader)
    paths = [
        [*up[:-1], *down]
        for subject in subjects
        for up in upward(links, subject, frozenset())
        for down in downward(links, subject, frozenset())
    ]
    named = unique(tuple(label for step in path if (label := reader.label(step)) is not None) for path in paths)
    return [Place(path=list(path)) for path in named if path]


def links(reader: Reader, subjects: list[Node]) -> list[Row]:
    found = [
        (subject, other, statement)
        for subject in subjects
        for row in query(reader.workspace, "links", [subject])
        if (other := node(row, "other")) is not None
        and (statement := node(row, "statement")) is not None
        and reader.current(statement)
    ]
    return [
        Link(
            value=reader.label(other),
            sources=[
                entry
                for this, that, statement in found
                if (this, that) == (subject, other)
                for entry in reader.entries(statement, subject)
            ],
            disputes=reader.disputes(
                [statement for this, that, statement in found if (this, that) == (subject, other)]
            ),
        )
        for subject, other in unique((subject, other) for subject, other, _ in found)
    ]


def steps(reader: Reader, view: str) -> list[tuple[Node, Node, Node, str | None]]:
    return [
        (out, given, statement, text(row, "logic"))
        for row in query(reader.workspace, view)
        if (out := node(row, "out")) is not None
        and (given := node(row, "in")) is not None
        and (statement := node(row, "statement")) is not None
        and reader.current(statement)
        and out != given
        and kind_of(out) != "version"
        and reader.tag(statement, out, given, PROV.wasDerivedFrom) != "rejected"
    ]


def step(reader: Reader, found: list[tuple[Node, Node, Node, str | None]], statement: Node, out: Node) -> Step:
    mine = [(given, logic) for this, given, said, logic in found if (this, said) == (out, statement)]
    activities = reader.activities(out, statement)
    return Step(
        value=reader.qualified(out),
        inputs=unique(label for given, _ in mine if (label := reader.qualified(given)) is not None),
        via=" | ".join(label for activity in activities if (label := reader.label(activity))) or None,
        description=" | ".join(text for activity in activities if (text := reader.described(activity))) or None,
        logic=next((logic for _, logic in mine if logic), None)
        or next((logic for activity in activities if (logic := reader.plan(activity))), None),
        sources=reader.entries(statement, out),
        lost_input=reader.lost(statement),
        held=reader.meaning(out),
        proposed=reader.meaning(out)
        and any(reader.tag(statement, out, given, PROV.wasDerivedFrom) == "proposed" for given, _ in mine),
        unnamed=reader.unnamed(statement, [given for given, _ in mine]),
    )


def parts(reader: Reader, subject: Node) -> list[Node]:
    return unique(
        part
        for predicate in (cr().field, DCTERMS.hasPart)
        for _, _, part, statement in reader.workspace.quads(subject, predicate, None, None)
        if isinstance(part, URIRef) and reader.current(statement)
    )


def from_code(reader: Reader, statement: Node) -> bool:
    return any(
        reader.workspace.quads(version, DCTERMS.type, kind("code"), None) for version, _ in reader.evidence(statement)
    )


def walk(reader: Reader, subjects: list[Node], view: str) -> tuple[list[Row], list[Node], set[Node], set[Node]]:
    found = reader.steps(view)
    downstream = view == "impact"
    seen: set[Node] = set()
    frontier = [*subjects]
    rows: list[Row] = []
    done: set[tuple[Node, Node]] = set()
    ends: list[Node] = []
    read: set[Node] = set()
    while frontier:
        current = frontier.pop(0)
        if current in seen:
            continue
        seen.add(current)
        mine = [(out, statement) for out, given, statement, _ in found if (given if downstream else out) == current]
        for out, statement in mine:
            if (statement, out) in done:
                continue
            done.add((statement, out))
            rows.append(step(reader, found, statement, out))
            match downstream:
                case True:
                    frontier.append(out)
                case False:
                    inputs = [other for this, other, said, _ in found if (this, said) == (out, statement)]
                    read |= set(inputs) if from_code(reader, statement) else set()
                    frontier += inputs
        stepped = [
            part
            for part in parts(reader, current)
            if any((given if downstream else out) == part for out, given, _, _ in found)
        ]
        frontier += stepped
        fed = [part for part in parts(reader, current) if any(given == part for _, given, _, _ in found)]
        match mine, stepped, downstream, fed:
            case [], [], False, [_, *_]:
                ends += fed
            case [], [], _, _:
                ends.append(current)
            case _:
                pass
    return rows, ends, read, seen


def derivation(
    reader: Reader, subjects: list[Node], view: str, skip: Sequence[Node] = ()
) -> tuple[list[Row], list[str], list[Node]]:
    rows, ends, read, seen = walk(reader, subjects, view)
    if view == "impact":
        return rows, [], []
    found = {end: alike(reader, end, seen) for end in unique(ends) if end not in skip and reader.labels.get(end)}
    gaps = [end for end, others in found.items() if end not in read or any(chain(reader, other) for other in others)]
    named: list[str] = []
    for end in gaps:
        ask(reader.workspace, end, reader.about(end), (reason("missing"), profile_part("origin")))
        others = [other.value for other in candidates(reader, end, seen)]
        reader.candidates[end] = f" {unlinked(others, 3)}".rstrip()
        named.append(
            " ".join(
                [f"{reader.qualified(end)}: stops here. No source says what loads it.", unlinked(others, None)]
            ).strip()
        )
    return rows, unique(named), gaps


def alike(reader: Reader, end: Node, skip: Collection[Node] = ()) -> list[Node]:
    _, _, _, below = walk(reader, [end], "impact")
    return unique(
        other
        for label in reader.labels.get(end, [])
        for other in reader.nodes(label)
        if other not in below and other not in skip and kind_of(other) != "version"
    )


def grouped(
    reader: Reader, subjects: list[Node], view: str, skip: Sequence[Node] = ()
) -> tuple[list[Row], list[str], list[Node], list[Group]]:
    found = [(subject, *derivation(reader, [subject], view, skip)) for subject in subjects]
    groups = [
        Group(
            subject=reader.qualified(subject) or reader.label(subject) or str(subject),
            rows=rows,
            missing=named,
            questions=reader.open_questions(ends, by_name=False, more=False),
            text="\n".join(line(row) for row in rows),
        )
        for subject, rows, named, ends in found
    ]
    rows = [row for _, found_rows, _, _ in found for row in found_rows]
    return (
        [row for index, row in enumerate(rows) if row not in rows[:index]],
        unique(name for _, _, named, _ in found for name in named),
        unique(end for _, _, _, ends in found for end in ends),
        groups,
    )


def spoken(group: Group) -> str:
    return "\n".join(
        [
            f"From {group.subject}:",
            *(f"  {text}" for text in group.text.splitlines()),
            *(f"  {gap}" for gap in group.missing),
            *(f"  Question: {ask}" for ask in group.questions),
        ]
    )


def candidates(reader: Reader, end: Node, skip: Collection[Node] = ()) -> list[Related]:
    others = alike(reader, end, skip)
    return [
        Related(
            value=f"{reader.qualified(other)}{chain(reader, other)}",
            sources=without_copies(
                [entry for statement in reader.about(other) for entry in reader.entries(statement, other)]
            ),
        )
        for other in others
    ]


def chain(reader: Reader, subject: Node) -> str:
    rows, _, _, _ = walk(reader, [subject], "derivation")
    found = [row for row in rows if isinstance(row, Step)]
    inputs = unique(given for row in found for given in row.inputs)
    vias = unique(row.via for row in found if row.via)
    match inputs, vias:
        case [], _:
            return ""
        case _, []:
            return f" (from {', '.join(inputs)})"
        case _:
            return f" (from {', '.join(inputs)} via {', '.join(vias)})"


def unlinked(others: list[str], shown: int | None) -> str:
    listed = others if shown is None else others[:shown]
    rest = len(others) - len(listed)
    match others:
        case []:
            return ""
        case _:
            more = f" and {rest} more" if rest else ""
            return f"No source links it to {len(others)} of the same name: {'; '.join(listed)}{more}."


def lineage(reader: Reader, subject: Node) -> list[str]:
    rows, _, _, _ = walk(reader, [subject], "derivation")
    path = unique(label for row in rows if isinstance(row, Step) for label in row.inputs if label != row.value)
    return [label for label in path if not any(other.startswith(f"{label}.") for other in path)]


def rules(reader: Reader, subjects: list[Node]) -> list[Row]:
    links = edges(reader)
    fields = {member for subject in subjects for path in downward(links, subject, frozenset()) for member in path}
    facts = [
        (field, statement, text(row, "value"), "key" in row)
        for row in query(reader.workspace, "rules")
        if (field := node(row, "field")) is not None
        and field in fields
        and (statement := node(row, "statement")) is not None
        and reader.current(statement)
    ]
    keys = unique((field, value, key) for field, _, value, key in facts)
    return [
        Rule(
            field=reader.label(field),
            value=value,
            key=key,
            sources=[
                entry
                for other, statement, said, flag in facts
                if (other, said, flag) == (field, value, key)
                for entry in reader.entries(statement, field)
            ],
        )
        for field, value, key in keys
    ]


def history(reader: Reader, subjects: list[Node]) -> list[Row]:
    facts = [
        (found, statement, value, text(row, "from"), text(row, "until"))
        for row in query(reader.workspace, "history", subjects)
        if (found := node(row, "node")) is not None
        and (statement := node(row, "statement")) is not None
        and kind_of(statement) == "statement"
        and (value := text(row, "value")) is not None
    ]
    eras = [
        Era(value=value, begin=begin, until=until, sources=reader.entries(statement, found))
        for found, statement, value, begin, until in unique(facts)
        if reader.as_of is None or begin is None or moment(begin) <= reader.as_of
    ]
    ordered: list[Era] = sorted(eras, key=lambda era: (era.begin or "", era.value))
    result: list[Row] = [*ordered]
    return result


def disputes(reader: Reader, subjects: list[Node]) -> list[Row]:
    result: list[Row] = [*reader.disputes([statement for subject in subjects for statement in reader.about(subject)])]
    return result


def profile(reader: Reader, subjects: list[Node]) -> tuple[list[Row], list[str]]:
    found = query(reader.workspace, "profile", subjects)
    parts = unique(part for row in found if (part := text(row, "part")) is not None)
    facts = [
        (part, subject, statement, value)
        for row in found
        if (part := text(row, "part")) is not None
        and (subject := node(row, "node")) is not None
        and (statement := node(row, "statement")) is not None
        and reader.current(statement)
        and (value := shown(reader, row.get("value"))) is not None
    ]
    keys = sorted(unique((part, value) for part, _, _, value in facts), key=lambda key: (parts.index(key[0]), key[1]))
    rows: list[Row] = [
        Part(
            part=part,
            value=value,
            sources=without_copies(
                [
                    entry
                    for said_part, subject, statement, said in facts
                    if (said_part, said) == (part, value)
                    for entry in reader.entries(statement, subject)
                ]
            ),
        )
        for part, value in keys
    ]
    unknown = [part for part in parts if part not in {part for part, _ in keys}]
    assets = [subject for subject in subjects if not reader.workspace.quads(subject, RDF.type, SKOS.Concept, None)]
    for subject in assets if unknown else []:
        ask(reader.workspace, subject, reader.about(subject), (reason("missing"), *map(profile_part, unknown)))
    return rows, unknown


def shown(reader: Reader, term: Term | None) -> str | None:
    match term:
        case URIRef():
            return reader.label(term)
        case None:
            return None
        case _:
            return str(term)


def cited(row: Row) -> list[Source]:
    match row:
        case Meaning():
            return [*row.sources, *(source for note in row.notes for source in note.sources)]
        case Code() | Link() | Step() | Rule() | Era() | Part():
            return row.sources
        case Place() | Dispute() | dict():
            return []


def line(row: Row) -> str:
    match row:
        case Meaning():
            head = " | ".join(value for value in [row.value, *(note.value for note in row.notes)] if value)
        case Step() if row.held:
            head = (
                f"{row.value} is held in {', '.join(row.inputs)}{' (proposed, not confirmed)' if row.proposed else ''}"
                + quote_marks(row)
            )
        case Step():
            head = " ".join(
                part
                for part in [
                    row.value or "",
                    f"<- {', '.join(row.inputs)}" if row.inputs else "",
                    f"via {row.via}" if row.via else "via step unknown",
                    f"({row.description})" if row.description else "",
                ]
                if part
            ) + quote_marks(row)
        case Era() | Link():
            head = row.value or ""
        case Code():
            head = f"{row.code} = {row.value}"
        case Place():
            head = " / ".join(row.path)
        case Rule():
            head = f"{row.field}: {row.value or ''}".rstrip(": ")
        case Part():
            head = f"{row.part}: {row.value or ''}".rstrip(": ")
        case Dispute():
            head = f"{row.who or ''} ({row.when or ''}): {row.why or ''}"
        case dict():
            head = " | ".join(value for value in row.values() if value)
    named = [found for source in cited(row) for found in [source.source or source.who] if found]
    return head + (f" [{', '.join(unique(named))}]" if named else "")


def quote_marks(row: Step) -> str:
    quotes = unique(one_line(source.quote) for source in row.sources if source.quote)
    match quotes, row.unnamed:
        case [], _:
            return " (no quote)"
        case _, []:
            return "".join(f' "{quote}"' for quote in quotes)
        case _:
            return "".join(f' "{quote}"' for quote in quotes) + f" (quote does not name {', '.join(row.unnamed)})"


def plain(reader: Reader, term: Term) -> str | None:
    match term:
        case URIRef():
            return reader.name(term)
        case _:
            return str(term)


def columns(reader: Reader, subjects: list[Node], view: str) -> list[Row]:
    found: list[Row] = [
        {name: plain(reader, term) for name, term in binding.items() if name != "statement"}
        for binding in query(reader.workspace, view, subjects)
        if (statement := node(binding, "statement")) is None or reader.current(statement)
    ]
    return found


def loops(sources: list[Source]) -> list[str]:
    cycles = {
        frozenset(chain): [source.source or "", *chain]
        for source in reversed(sources)
        if source.loop
        for chain in source.chains
    }
    return [" → ".join(cycle) for cycle in cycles.values()]


def tied(reader: Reader, targets: list[Node]) -> list[Related]:
    return [
        Related(
            value=f"{reader.label(meaning) or meaning} is held in {reader.qualified(home) or reader.label(home) or home}",
            sources=without_copies(reader.entries(statement, meaning)),
        )
        for statement in sorted(targets, key=str)
        if reader.current(statement)
        for meaning, _, home, _ in reader.workspace.quads(None, PROV.wasDerivedFrom, None, statement)
        if isinstance(home, URIRef | BNode)
        and reader.meaning(meaning)
        and reader.tag(statement, meaning, home, PROV.wasDerivedFrom) == "proposed"
    ]


def held(values: list[Related]) -> str:
    match values:
        case []:
            return plain_ask("tie", "")
        case [one]:
            return f"{one.value}. Is that right?"
        case _:
            first = [value.value for value in values[:3]]
            more = f" and {len(values) - len(first)} more" if len(values) > len(first) else ""
            return f"Are these {len(values)} proposed homes of meanings right? {'; '.join(first)}{more}."


def topic_questions(workspace: Workspace) -> None:
    reader = Reader(workspace, None)
    for concept, statements in reader.proposals().items():
        gather(workspace, concept, statements, reason("topic"))
    gather(workspace, atlas()["meaning-ties"], reader.ties(), reason("tie"))


def answer(
    workspace: Workspace,
    subject: str,
    view: str,
    as_of: datetime | None = None,
    policy: list[str] | None = None,
) -> Answer:
    topic_questions(workspace)
    settings = load(workspace)
    reader = Reader(workspace, as_of, settings.authority if policy is None else ())
    chosen = policy if policy is not None else settings.policy
    subjects = reader.nodes(subject)
    questions: dict[Node, str] = {}
    unknown: list[str] = []
    ends: list[Node] = []
    loose: list[Related] = []
    sets: list[Group] = []
    match view:
        case "profile":
            rows, unknown = profile(reader, subjects)
        case "meaning":
            rows, questions, loose = meaning(reader, subjects, chosen, subject)
            _, unknown, ends, sets = grouped(reader, subjects, "derivation", subjects)
            sets = [found for found in sets if found.rows]
        case "code":
            rows, questions = code(reader, subjects, chosen, subject)
        case "location":
            rows = location(reader, subjects)
        case "links":
            rows = links(reader, subjects)
        case "derivation" | "impact":
            rows, unknown, ends, sets = grouped(reader, subjects, view)
        case "rules":
            rows = rules(reader, subjects)
        case "history":
            rows = history(reader, subjects)
        case "disputes":
            rows = disputes(reader, subjects)
        case _:
            rows = columns(reader, subjects, view)
    sources = [source for row in rows for source in cited(row)]
    statements = [statement for found in subjects for statement in reader.about(found)]
    gaps: list[str] = [
        *([subject] if not rows else []),
        *(name for statement in statements for name in reader.unread(statement)),
        *loops(sources),
        *unknown,
    ]
    missing = unique(gaps)
    return Answer(
        subject=subject,
        view=view,
        policy=chosen,
        rows=rows,
        missing=missing,
        questions=unique([*questions.values(), *reader.open_questions([*subjects, *ends], list(questions))]),
        notes=loose,
        groups=sets,
        text="\n\n".join(
            [
                *(["\n".join(line(row) for row in rows)] if view == "meaning" or not sets else []),
                *(spoken(group) for group in sets),
            ]
        ),
    )


def unmatched(workspace: Workspace, rules: Sequence[Authority]) -> tuple[list[str], list[str]]:
    reader = Reader(workspace, None)
    agents = {
        agent
        for _, _, agent, _ in workspace.quads(None, PROV.wasAttributedTo, None, None)
        if isinstance(agent, URIRef) and agent != skill()
    }
    known = {
        key for agent in agents for key in [str(agent), *(label.casefold() for label in reader.labels.get(agent, []))]
    }
    concepts = {concept for _, _, concept, _ in workspace.quads(None, DCTERMS.subject, None, None)}
    topics = {
        name
        for concept in reader.broader([concept for concept in concepts if isinstance(concept, URIRef | BNode)])
        for name in [
            str(concept),
            *(str(label) for _, _, label, _ in workspace.quads(concept, SKOS.prefLabel, None, None)),
        ]
    }
    people = unique(
        person
        for rule in rules
        for person in rule.people
        if not {person, person.casefold(), str(person_iri(person))} & known
    )
    return people, unique(rule.topic for rule in rules if rule.topic not in topics)
