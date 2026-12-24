from dataclasses import dataclass
from enum import Enum

from rdflib import Graph, Namespace
from rdflib.namespace import OWL, PROV, SKOS


@dataclass(frozen=True)
class Term:
    id: str
    label: str


class Property(Enum):
    INSTANCE_OF = Term("P1", "instance of")
    PART_OF = Term("P3", "part of")
    PATH = Term("P4", "path")
    CONTENT_HASH = Term("P5", "content hash")
    LOCATION = Term("P6", "location")
    INVENTORY_REASON = Term("P7", "inventory reason")


class Spaces:
    def __init__(self, base: str) -> None:
        self.node = Namespace(base)
        self.direct = Namespace(f"{base}prop/direct/")
        self.claim = Namespace(f"{base}prop/")
        self.simple = Namespace(f"{base}prop/statement/")
        self.wikibase = Namespace("http://wikiba.se/ontology#")
        self.schema_org = Namespace("http://schema.org/")
        self.annotation = Namespace("http://www.w3.org/ns/oa#")

    def bind_prefixes(self, graph: Graph) -> None:
        for prefix, space in (
            ("wikibase", self.wikibase),
            ("prov", PROV),
            ("schema", self.schema_org),
            ("skos", SKOS),
            ("owl", OWL),
            ("oa", self.annotation),
            ("wd", self.node),
            ("wdt", self.direct),
            ("p", self.claim),
            ("ps", self.simple),
        ):
            graph.bind(prefix, space)
