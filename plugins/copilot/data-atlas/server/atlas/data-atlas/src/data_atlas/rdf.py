import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, PROV, SKOS

from data_atlas.store import DateTimeValue, DecimalValue, EntityValue, Store, StringValue, opened

WIKIBASE = Namespace("http://wikiba.se/ontology#")
OA = Namespace("http://www.w3.org/ns/oa#")


def decimal_text(number: Decimal) -> str:
    shown = format(number, "f")
    return shown if "." in shown else f"{shown}.0"


def literal(value: StringValue | DecimalValue | DateTimeValue) -> Literal:
    match value:
        case StringValue(value=text):
            return Literal(text, datatype=XSD.string)
        case DecimalValue(value=number):
            return Literal(decimal_text(number), datatype=XSD.decimal, normalize=False)
        case DateTimeValue(value=moment):
            return Literal(moment.isoformat(), datatype=XSD.dateTime, normalize=False)


def exported(store: Store) -> Graph:
    base = store.base
    node = Namespace(base)
    direct = Namespace(f"{base}prop/direct/")
    claim = Namespace(f"{base}prop/")
    simple = Namespace(f"{base}prop/statement/")
    graph = Graph()
    for prefix, space in (
        ("wikibase", WIKIBASE),
        ("prov", PROV),
        ("skos", SKOS),
        ("oa", OA),
        ("wd", node),
        ("wdt", direct),
        ("p", claim),
        ("ps", simple),
    ):
        graph.bind(prefix, space)
    used: set[str] = set()
    for entity in store.entities():
        target = store.redirect_of(entity)
        if target is not None:
            graph.add((node[entity], OWL.sameAs, node[target]))
            continue
        if store.removed(entity):
            continue
        subject = node[entity]
        match entity[0]:
            case "P":
                graph.add((subject, RDF.type, WIKIBASE.Property))
                graph.add((subject, WIKIBASE.directClaim, direct[entity]))
                graph.add((subject, WIKIBASE.claim, claim[entity]))
                graph.add((subject, WIKIBASE.statementProperty, simple[entity]))
            case _:
                graph.add((subject, RDF.type, WIKIBASE.Item))
        label = store.label(entity)
        if label is not None:
            graph.add((subject, RDFS.label, Literal(label)))
        for alias in store.aliases(entity):
            graph.add((subject, SKOS.altLabel, Literal(alias)))
        for mention in store.mentions(entity):
            annotation = node[mention.id]
            target = BNode()
            position = BNode()
            quoted = BNode()
            graph.add((annotation, RDF.type, OA.Annotation))
            graph.add((annotation, OA.hasBody, subject))
            graph.add((annotation, OA.hasTarget, target))
            graph.add((annotation, PROV.wasDerivedFrom, node[mention.reference]))
            graph.add((target, RDF.type, OA.SpecificResource))
            graph.add((target, OA.hasSource, node[mention.file]))
            graph.add((target, OA.hasSelector, position))
            graph.add((target, OA.hasSelector, quoted))
            graph.add((position, RDF.type, OA.TextPositionSelector))
            graph.add((position, OA.start, Literal(mention.start)))
            graph.add((position, OA.end, Literal(mention.end)))
            graph.add((quoted, RDF.type, OA.TextQuoteSelector))
            graph.add((quoted, OA.exact, Literal(mention.quote)))
            used.add(mention.reference)
        for statement in store.statements(entity):
            match statement.value:
                case EntityValue(id=found):
                    value: URIRef | Literal = node[found]
                case other:
                    value = literal(other)
            statement_node = node[statement.id]
            graph.add((subject, direct[statement.property], value))
            graph.add((subject, claim[statement.property], statement_node))
            graph.add((statement_node, RDF.type, WIKIBASE.Statement))
            graph.add((statement_node, simple[statement.property], value))
            for reference in statement.references:
                graph.add((statement_node, PROV.wasDerivedFrom, node[reference]))
                used.add(reference)
    for reference in store.references():
        if reference.id not in used:
            continue
        reference_node = node[reference.id]
        agent_node = node[f"agent/{reference.agent.kind}/{quote(reference.agent.name, safe='')}"]
        graph.add((reference_node, RDF.type, WIKIBASE.Reference))
        graph.add((reference_node, PROV.wasAttributedTo, agent_node))
        graph.add((reference_node, PROV.hadPrimarySource, URIRef(reference.material)))
        graph.add((agent_node, RDF.type, PROV[reference.agent.kind]))
        graph.add((agent_node, RDFS.label, Literal(reference.agent.name)))
    return graph


def main() -> None:
    match sys.argv[1:]:
        case []:
            store = opened()
        case [path]:
            store = opened(Path(path).expanduser().resolve())
        case _:
            sys.exit("usage: data-atlas-export [DATABASE]")
    try:
        sys.stdout.write(exported(store).serialize(format="turtle"))
    finally:
        store.close()


if __name__ == "__main__":
    main()
