import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import BNode, Dataset, Graph, Literal, Namespace, URIRef, Variable
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.namespace import DCTERMS, PROV, RDF, RDFS, SKOS, XSD

from data_atlas import export

type Term = URIRef | BNode | Literal
type Quad = tuple[Term, URIRef, Term, URIRef | BNode]


def oa() -> Namespace:
    return Namespace(export.prefixes()["oa"])


def source_scheme() -> str:
    return "source:"


def wildcard_prefix() -> str:
    return "any"


def widened() -> dict[URIRef, tuple[URIRef, ...]]:
    labels = (RDFS.label, SKOS.prefLabel, SKOS.altLabel, SKOS.hiddenLabel, DCTERMS.title)
    notes = (SKOS.note, SKOS.definition, SKOS.scopeNote, SKOS.editorialNote, SKOS.example)
    return {
        RDFS.label: labels,
        SKOS.note: notes,
        DCTERMS.description: (DCTERMS.description, RDFS.comment, *notes),
        PROV.endedAtTime: (PROV.startedAtTime, PROV.endedAtTime),
    }


def quoting() -> frozenset[URIRef]:
    return frozenset(
        {
            SKOS.note,
            SKOS.definition,
            SKOS.scopeNote,
            SKOS.editorialNote,
            SKOS.example,
            DCTERMS.description,
            RDFS.comment,
            PROV.value,
            oa().exact,
            oa().bodyValue,
            URIRef("https://schema.org/error"),
        }
    )


def is_wildcard(node: Term | URIRef | BNode) -> bool:
    return isinstance(node, BNode) and str(node).startswith(wildcard_prefix())


def load(path: Path) -> Dataset:
    match json.loads(path.read_text()):
        case {"@context": str(), **rest}:
            document = {**rest, "@context": export.context()["@context"]}
        case other:
            document = other
    return Dataset().parse(data=json.dumps(document), format="json-ld")


def graph_name(graph: object) -> URIRef | BNode:
    match graph:
        case Graph(identifier=URIRef() | BNode() as found):
            return found
        case URIRef() | BNode():
            return graph
        case _:
            return DATASET_DEFAULT_GRAPH_ID


def quads(dataset: Dataset) -> list[Quad]:
    found: list[Quad] = []
    for s, p, o, g in dataset.quads():
        match s, p, o:
            case URIRef() | BNode(), URIRef(), URIRef() | BNode() | Literal():
                found.append((s, p, o, graph_name(g)))
            case _:
                pass
    return found


def put(dataset: Dataset, quad: Quad) -> None:
    s, p, o, g = quad
    dataset.graph(g).add((s, p, o))


def materialize(dataset: Dataset, tag: str) -> Dataset:
    out = Dataset()
    sources: dict[str, BNode] = {}

    def term[T: Term | URIRef | BNode](node: T) -> T | BNode:
        match node:
            case URIRef() if str(node).startswith(source_scheme()):
                path = str(node).removeprefix(source_scheme())
                if path not in sources:
                    sources[path] = BNode(f"src{len(sources)}.{tag}")
                return sources[path]
            case BNode():
                return BNode(f"{node}.{tag}")
            case _:
                return node

    for s, p, o, g in quads(dataset):
        put(out, (term(s), p, term(o), term(g)))
    for path, node in sources.items():
        put(out, (node, DCTERMS.identifier, Literal(path), DATASET_DEFAULT_GRAPH_ID))
    return out


def merge(datasets: Iterable[Dataset]) -> Dataset:
    out = Dataset()
    for index, dataset in enumerate(datasets):
        for quad in quads(materialize(dataset, f"d{index}")):
            put(out, quad)
    return out


def normalized(text: str) -> str:
    return text.strip().rstrip(".,;:").strip()


@dataclass(frozen=True)
class Var:
    name: str


type Slot = Var | URIRef | Literal


@dataclass(frozen=True)
class Triple:
    subject: Slot
    predicates: tuple[URIRef, ...]
    predicate: URIRef
    obj: Slot
    graph: Var | URIRef


@dataclass
class Pattern:
    triples: list[Triple] = field(default_factory=list)
    groups: list[set[Var]] = field(default_factory=list)
    labels: dict[str, Var] = field(default_factory=dict)
    graph_vars: list[Var] = field(default_factory=list)


def literal_fits(expected: Literal, found: Term, predicate: URIRef) -> bool:
    if not isinstance(found, Literal):
        return False
    match expected.datatype:
        case None | XSD.string:
            text = str(found)
            if predicate == DCTERMS.identifier:
                return text.endswith(str(expected))
            if predicate in quoting():
                return normalized(str(expected)) in text
            return normalized(text) == normalized(str(expected))
        case _:
            return found.eq(expected) is True or found == expected


def build(expected: Dataset, distinct: list[list[str]]) -> Pattern:
    pattern = Pattern()
    wildcards = {g for *_, g in quads(expected) if is_wildcard(g)}

    def slot(node: Term | URIRef | BNode) -> Slot:
        match node:
            case BNode():
                label = str(node).rsplit(".", 1)[0]
                return pattern.labels.setdefault(label, Var(label))
            case Literal() | URIRef():
                return node

    for index, (s, p, o, g) in enumerate(sorted(quads(expected), key=str)):
        if g == DATASET_DEFAULT_GRAPH_ID and s in wildcards:
            continue
        match g:
            case _ if g == DATASET_DEFAULT_GRAPH_ID:
                graph: Var | URIRef = DATASET_DEFAULT_GRAPH_ID
            case _ if g in wildcards:
                graph = Var(f"?w{index}")
            case BNode():
                graph = pattern.labels.setdefault(str(g).rsplit(".", 1)[0], Var(str(g).rsplit(".", 1)[0]))
                if graph not in pattern.graph_vars:
                    pattern.graph_vars.append(graph)
            case _:
                graph = g
        pattern.triples.append(Triple(slot(s), widened().get(p, (p,)), p, slot(o), graph))
    pattern.groups.append(set(pattern.graph_vars))
    for group in distinct:
        missing = [label for label in group if label not in pattern.labels]
        if missing:
            raise KeyError(f"unknown blank nodes {missing}")
        pattern.groups.append({pattern.labels[label] for label in group})
    return pattern


type Bindings = dict[Var, Term | URIRef | BNode]
type Index = dict[URIRef, list[Quad]]


def index(dataset: Dataset) -> Index:
    found: Index = {}
    for quad in quads(dataset):
        found.setdefault(quad[1], []).append(quad)
    return found


def unify(slot: Slot, value: Term | URIRef | BNode, bindings: Bindings, pattern: Pattern) -> Bindings | None:
    match slot:
        case Var():
            if slot in bindings:
                return bindings if bindings[slot] == value else None
            clash = any(
                bindings.get(other) == value for group in pattern.groups if slot in group for other in group if other != slot
            )
            return None if clash else {**bindings, slot: value}
        case _:
            return bindings if slot == value else None


def bound(triple: Triple, bindings: Bindings) -> int:
    return sum(not isinstance(slot, Var) or slot in bindings for slot in (triple.subject, triple.obj, triple.graph))


def solve(pattern: Pattern, found: Index, todo: list[Triple], bindings: Bindings) -> Iterable[Bindings]:
    if not todo:
        yield bindings
        return
    triple = max(todo, key=lambda candidate: bound(candidate, bindings))
    rest = [other for other in todo if other is not triple]
    for predicate in triple.predicates:
        for s, _, o, g in found.get(predicate, []):
            if isinstance(triple.graph, Var) and g == DATASET_DEFAULT_GRAPH_ID:
                continue
            step = unify(triple.subject, s, bindings, pattern)
            match triple.obj:
                case Literal() as expected:
                    step = step if step is not None and literal_fits(expected, o, triple.predicate) else None
                case other:
                    step = unify(other, o, step, pattern) if step is not None else None
            step = unify(triple.graph, g, step, pattern) if step is not None else None
            if step is not None:
                yield from solve(pattern, found, rest, step)


def entails(produced: Dataset, expected: Dataset, distinct: list[list[str]]) -> bool:
    pattern = build(materialize(expected, "q"), distinct)
    return next(iter(solve(pattern, index(produced), pattern.triples, {})), None) is not None


def matches(produced: Dataset, expected: Dataset, distinct: list[list[str]], count: list[str]) -> int:
    pattern = build(materialize(expected, "q"), distinct)
    names = [pattern.labels[label] for label in count] or pattern.graph_vars
    solutions = solve(pattern, index(produced), pattern.triples, {})
    return len({tuple(solution[name] for name in names) for solution in solutions})


def named_graphs(dataset: Dataset) -> list[URIRef | BNode]:
    return sorted({g for *_, g in quads(dataset) if g != DATASET_DEFAULT_GRAPH_ID}, key=str)


def evidence(dataset: Dataset, graph: URIRef | BNode) -> list[tuple[str, str]]:
    rows = dataset.query(
        """
        SELECT ?path ?quote WHERE {
            ?g prov:wasDerivedFrom ?e .
            ?e oa:hasSource ?s .
            ?s dct:identifier ?path .
            ?e oa:hasSelector ?selector .
            ?selector oa:exact ?quote .
        }
        """,
        initNs={"prov": PROV, "oa": oa(), "dct": DCTERMS},
        initBindings={"g": graph},
    )
    return [(str(row[Variable("path")]), str(row[Variable("quote")])) for row in rows.bindings]


def made_by_software(dataset: Dataset, graph: URIRef | BNode) -> bool:
    answer = dataset.query(
        """
        ASK {
            ?g prov:wasAttributedTo ?agent .
            ?agent a prov:SoftwareAgent .
            ?g prov:wasDerivedFrom ?input .
        }
        """,
        initNs={"prov": PROV},
        initBindings={"g": graph},
    )
    return bool(answer.askAnswer)


def literals(dataset: Dataset) -> list[str]:
    return [str(o) for _, _, o, _ in quads(dataset) if isinstance(o, Literal)]


def statement_numbers(dataset: Dataset) -> list[tuple[str, str, str]]:
    graphs = set(named_graphs(dataset))
    return [
        (str(s), str(p), str(o))
        for s, p, o, g in quads(dataset)
        if g == DATASET_DEFAULT_GRAPH_ID and s in graphs and isinstance(o, Literal) and isinstance(o.value, int | float)
    ]


def used_terms(dataset: Dataset) -> set[str]:
    found = {str(p) for _, p, _, _ in quads(dataset)}
    return found | {str(o) for _, p, o, _ in quads(dataset) if p == RDF.type}


def notations(dataset: Dataset) -> set[str]:
    return {str(o) for _, p, o, _ in quads(dataset) if p == SKOS.notation}


def texts(dataset: Dataset) -> list[str]:
    return [str(o) for _, _, o, _ in quads(dataset) if isinstance(o, Literal) and o.datatype in {None, XSD.string}]
