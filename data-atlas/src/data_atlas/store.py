import hashlib
import json
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pyoxigraph as ox
from pydantic import JsonValue
from rdflib import BNode, Literal, URIRef
from rdflib.graph import DATASET_DEFAULT_GRAPH_ID
from rdflib.namespace import RDF, XSD

from data_atlas import export, model
from data_atlas.terms import urn

type Node = URIRef | BNode
type Term = URIRef | BNode | Literal
type Quad = tuple[Node, URIRef, Term, Node]


def default() -> URIRef:
    return DATASET_DEFAULT_GRAPH_ID


def now() -> Literal:
    return Literal(datetime.now(UTC).isoformat(), datatype=XSD.dateTime)


def digest(data: bytes | str) -> str:
    match data:
        case str():
            return hashlib.sha256(data.encode()).hexdigest()
        case bytes():
            return hashlib.sha256(data).hexdigest()


def fresh(kind: str) -> URIRef:
    return urn()[f"{kind}:{uuid4().hex}"]


def node_to_ox(term: Node) -> ox.NamedNode | ox.BlankNode:
    match term:
        case URIRef():
            return ox.NamedNode(str(term))
        case BNode():
            return ox.BlankNode(str(term))


def term_to_ox(term: Term) -> ox.NamedNode | ox.BlankNode | ox.Literal:
    match term:
        case URIRef() | BNode():
            return node_to_ox(term)
        case Literal() if term.language:
            return ox.Literal(str(term), language=term.language)
        case Literal() if term.datatype:
            return ox.Literal(str(term), datatype=ox.NamedNode(str(term.datatype)))
        case Literal():
            return ox.Literal(str(term))


def graph_to_ox(graph: Node) -> ox.NamedNode | ox.BlankNode | ox.DefaultGraph:
    match graph:
        case _ if graph == default():
            return ox.DefaultGraph()
        case _:
            return node_to_ox(graph)


def from_ox(term: object) -> Term:
    match term:
        case ox.NamedNode():
            return URIRef(term.value)
        case ox.BlankNode():
            return BNode(term.value)
        case ox.Literal() if term.language:
            return Literal(term.value, lang=term.language)
        case ox.Literal() if term.datatype.value not in {
            str(XSD.string),
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#langString",
        }:
            return Literal(term.value, datatype=URIRef(term.datatype.value))
        case ox.Literal():
            return Literal(term.value)
        case _:
            return default()


def node_of(term: object) -> Node:
    match from_ox(term):
        case URIRef() | BNode() as found:
            return found
        case _:
            return default()


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        (root / "snapshots").mkdir(exist_ok=True)
        self.store = ox.Store(str(root / "store"))

    def add(self, quads: Iterable[Quad]) -> None:
        self.store.extend(
            ox.Quad(node_to_ox(s), ox.NamedNode(str(p)), term_to_ox(o), graph_to_ox(g)) for s, p, o, g in quads
        )
        self.store.flush()

    def quads(
        self,
        subject: Node | None = None,
        predicate: URIRef | None = None,
        obj: Term | None = None,
        graph: Node | None = None,
    ) -> list[Quad]:
        found = self.store.quads_for_pattern(
            node_to_ox(subject) if subject is not None else None,
            ox.NamedNode(str(predicate)) if predicate is not None else None,
            term_to_ox(obj) if obj is not None else None,
            graph_to_ox(graph) if graph is not None else None,
        )
        return [
            (node_of(q.subject), URIRef(q.predicate.value), from_ox(q.object), node_of(q.graph_name)) for q in found
        ]

    def has_statement(self, graph: URIRef) -> bool:
        return self.store.contains_named_graph(ox.NamedNode(str(graph))) or bool(
            self.quads(graph, None, None, default())
        )

    def keep(self, key: str, text: bytes) -> None:
        path = self.root / "snapshots" / key
        if not path.exists():
            path.write_bytes(text)

    def snapshot(self, key: str) -> str | None:
        path = self.root / "snapshots" / key
        match path.is_file():
            case True:
                return path.read_bytes().decode("utf-8", errors="replace")
            case False:
                return None


def term_json(term: Term) -> JsonValue:
    match term:
        case Literal() if term.language:
            return {"@value": str(term), "@language": term.language}
        case Literal() if term.datatype:
            return {"@value": str(term), "@type": str(term.datatype)}
        case Literal():
            return {"@value": str(term)}
        case BNode():
            return {"@id": f"_:{term}"}
        case URIRef():
            return {"@id": str(term)}


def node_json(node: Node) -> str:
    match node:
        case BNode():
            return f"_:{node}"
        case URIRef():
            return str(node)


type Entry = dict[str, list[JsonValue] | str]


def objects(quads: list[Quad]) -> dict[str, Entry]:
    found: dict[str, Entry] = {}
    for s, p, o, _ in sorted(quads, key=str):
        entry = found.setdefault(node_json(s), {"@id": node_json(s)})
        key = "@type" if p == RDF.type else str(p)
        current = entry.get(key)
        match current:
            case list():
                items: list[JsonValue] = current
            case _:
                items = []
        items.append(str(o) if p == RDF.type else term_json(o))
        entry[key] = items
    return found


def embed(entry: Entry, pool: dict[str, Entry], seen: frozenset[str]) -> dict[str, JsonValue]:
    def value(item: JsonValue) -> JsonValue:
        match item:
            case {"@id": str(name)} if name in pool and name not in seen:
                return embed(pool[name], pool, seen | {name})
            case _:
                return item

    def values(key: str, items: list[JsonValue] | str) -> JsonValue:
        match key, items:
            case "@type", _:
                return items
            case _, list():
                return [value(item) for item in items]
            case _:
                return items

    return {key: values(key, items) for key, items in entry.items()}


def export_document(workspace: Workspace) -> model.Document:
    quads = workspace.quads()
    names = sorted(
        {node_json(g) for *_, g in quads if g != default()}
        | {node_json(s) for s, *_ in quads if str(s).startswith(str(urn()["statement:"]))}
    )
    pool = objects([quad for quad in quads if quad[3] == default()])
    graphs = [
        {
            **embed(
                pool.get(name, {"@id": name}),
                {key: found for key, found in pool.items() if key not in names},
                frozenset({name}),
            ),
            "@graph": list(objects([quad for quad in quads if node_json(quad[3]) == name]).values()),
        }
        for name in names
    ]
    return model.Document.model_validate({"@context": export.context()["@context"], "@graph": graphs})


def dump(document: model.Document) -> str:
    return json.dumps(document.model_dump(mode="json", by_alias=True, exclude_none=True), ensure_ascii=False, indent=1)
