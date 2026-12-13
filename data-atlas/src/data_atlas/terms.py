import json
from functools import cache
from pathlib import Path

from rdflib import Dataset, Graph, Namespace, URIRef, namespace
from rdflib.namespace import DefinedNamespaceMeta

from data_atlas import export


def oa() -> Namespace:
    return Namespace(export.prefixes()["oa"])


def schema() -> Namespace:
    return Namespace(export.prefixes()["schema"])


def atlas() -> Namespace:
    return Namespace(export.prefixes()["atlas"])


def urn() -> Namespace:
    return Namespace("urn:atlas:")


def skill() -> URIRef:
    return urn()["agent:skill"]


def cause(name: str) -> URIRef:
    return atlas()[f"failure-cause/{name}"]


def kind(name: str) -> URIRef:
    return atlas()[f"source-kind/{name}"]


def governed() -> tuple[str, ...]:
    return tuple(export.prefixes()[prefix] for prefix in ("prov", "dcat", "skos", "oa", "adms", "dct", "schema", "cr"))


@cache
def official() -> frozenset[str]:
    graph = Graph()
    root = Path(__file__).resolve().parents[2] / "sources"
    for name in ("dcat3.ttl", "oa.ttl", "croissant.ttl", "adms.ttl"):
        graph.parse(root / name)
    return frozenset(str(subject) for subject in graph.subjects() if isinstance(subject, URIRef))


def closed() -> list[DefinedNamespaceMeta]:
    return [
        namespace.PROV,
        namespace.SKOS,
        namespace.DCTERMS,
        namespace.OWL,
        namespace.RDFS,
        namespace.RDF,
        namespace.SDO,
    ]


def adopted(iri: str) -> bool:
    return not iri.startswith(governed()) or iri in official() or any(URIRef(iri) in found for found in closed())


def adms_status() -> URIRef:
    return URIRef(export.prefixes()["adms"] + "status")


def reason(name: str) -> URIRef:
    return atlas()[f"question-reason/{name}"]


@cache
def kind_labels() -> dict[str, str]:
    path = Path(__file__).resolve().parents[2] / "vocab" / "change-kind.jsonld"
    document = {**json.loads(path.read_text()), "@context": export.context()["@context"]}
    dataset = Dataset().parse(data=json.dumps(document), format="json-ld")
    notations = {s: str(o) for s, p, o, _ in dataset.quads() if p == namespace.SKOS.notation}
    return {
        notations[s]: str(o)
        for s, p, o, _ in sorted(dataset.quads(), key=str)
        if p == namespace.SKOS.prefLabel and s in notations
    }
