import re
from collections.abc import Iterable

from rdflib import URIRef
from rdflib.namespace import PROV

from data_atlas.changes import kind_of
from data_atlas.store import Quad, Term


def link_predicates() -> frozenset[URIRef]:
    return frozenset({PROV.wasDerivedFrom, PROV.used, PROV.wasGeneratedBy, PROV.generated, PROV.qualifiedDerivation})


def link_quads(content: Iterable[Quad], ended: set[Term]) -> list[Quad]:
    return [
        quad
        for quad in content
        if quad[1] in link_predicates() and kind_of(quad[2]) == "other" and quad[2] not in ended
    ]


def flat(words: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\[\]\"`]", "", words)).strip().lower()


def names(quotes: Iterable[str], label: str) -> bool:
    wanted = flat(label)
    return bool(wanted) and any(re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", flat(quote)) for quote in quotes)


def one_line(quote: str) -> str:
    return " ".join(quote.split())
