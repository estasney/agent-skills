import sys
from decimal import Decimal
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, PROV, SKOS

from data_atlas.store import DateTimeValue, DecimalValue, EntityValue, Store, StringValue, database_path, opened

WIKIBASE = Namespace("http://wikiba.se/ontology#")
SCHEMA = Namespace("http://schema.org/")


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
        ("schema", SCHEMA),
        ("skos", SKOS),
        ("owl", OWL),
        ("wd", node),
        ("wdt", direct),
        ("p", claim),
        ("ps", simple),
    ):
        graph.bind(prefix, space)
    used: set[str] = set()
    for entity in store.entities():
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
        description = store.description(entity)
        if description is not None:
            graph.add((subject, SCHEMA.description, Literal(description)))
        for alias in store.aliases(entity):
            graph.add((subject, SKOS.altLabel, Literal(alias)))
        for statement in store.statements(entity):
            value = node[statement.value.id] if isinstance(statement.value, EntityValue) else literal(statement.value)
            statement_node = node[statement.id]
            graph.add((subject, direct[statement.property], value))
            graph.add((subject, claim[statement.property], statement_node))
            graph.add((statement_node, RDF.type, WIKIBASE.Statement))
            graph.add((statement_node, simple[statement.property], value))
            for reference in statement.references:
                graph.add((statement_node, PROV.wasDerivedFrom, node[reference]))
                used.add(reference)
    for entity, target in store.redirects():
        graph.add((node[entity], OWL.sameAs, node[target]))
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
            store = opened(database_path())
            try:
                sys.stdout.write(exported(store).serialize(format="turtle"))
            finally:
                store.close()
        case _:
            sys.exit("usage: data-atlas-export, with DATA_ATLAS_DATABASE set")


if __name__ == "__main__":
    main()
