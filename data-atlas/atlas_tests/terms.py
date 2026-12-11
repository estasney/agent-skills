import json
from collections.abc import Callable
from pathlib import Path

from pydantic import JsonValue
from rdflib import Dataset, Graph, URIRef, namespace
from rdflib.namespace import DefinedNamespaceMeta

from data_atlas import export

type Checker = Callable[[str], bool]


def expand(term: str) -> str:
    prefix, _, local = term.partition(":")
    match export.prefixes().get(prefix):
        case None:
            return term
        case found:
            return found + local


def to_rdf(document: dict[str, JsonValue]) -> Dataset:
    inline = {**document, "@context": export.context()["@context"]}
    return Dataset().parse(data=json.dumps(inline), format="json-ld")


def official_checker(root: Path) -> Checker:
    graph = Graph()
    for name in ("dcat3.ttl", "oa.ttl", "croissant.ttl", "adms.ttl"):
        graph.parse(root / "sources" / name)
    parsed = {str(subject) for subject in graph.subjects() if isinstance(subject, URIRef)}
    closed: list[DefinedNamespaceMeta] = [
        namespace.PROV,
        namespace.SKOS,
        namespace.DCTERMS,
        namespace.OWL,
        namespace.RDFS,
        namespace.RDF,
        namespace.SDO,
    ]

    def check(iri: str) -> bool:
        return iri in parsed or any(URIRef(iri) in vocabulary for vocabulary in closed)

    return check


def governed_namespaces() -> tuple[str, ...]:
    return tuple(export.prefixes()[prefix] for prefix in ("prov", "dcat", "skos", "oa", "adms", "dct", "schema", "cr"))
