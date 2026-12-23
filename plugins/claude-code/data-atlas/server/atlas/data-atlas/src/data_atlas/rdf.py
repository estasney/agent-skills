import sys
from decimal import Decimal
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, PROV, SKOS

from data_atlas.settings import BadSettings, DatabaseSettings, get_variable_name, load_settings
from data_atlas.store import (
    Closed,
    DateTimeValue,
    DecimalValue,
    EntityId,
    EntityValue,
    Store,
    StringValue,
    number,
    opened,
    rows,
    text,
)


def wikibase() -> Namespace:
    return Namespace("http://wikiba.se/ontology#")


def schema_org() -> Namespace:
    return Namespace("http://schema.org/")


def web_annotation() -> Namespace:
    return Namespace("http://www.w3.org/ns/oa#")


class Mentioned(Closed):
    annotation: int
    entity: EntityId
    file: EntityId
    start: int
    end: int
    exact: str


def mentioned(store: Store) -> list[Mentioned]:
    if not rows(store.connection, "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'annotation'"):
        return []
    return [
        Mentioned(
            annotation=number(annotation),
            entity=text(entity),
            file=text(file),
            start=number(start),
            end=number(end),
            exact=text(exact),
        )
        for annotation, entity, file, start, end, exact in rows(
            store.connection,
            "SELECT m.annotation, m.entity, a.file, a.start, a.stop, a.exact FROM entity_mention m "
            "JOIN annotation a ON a.id = m.annotation ORDER BY m.annotation",
        )
    ]


def annotated(graph: Graph, node: Namespace, mention: Mentioned) -> None:
    oa = web_annotation()
    annotation = node[f"mention/{mention.annotation}"]
    target = node[f"mention/{mention.annotation}/target"]
    position = node[f"mention/{mention.annotation}/position"]
    quoted = node[f"mention/{mention.annotation}/quote"]
    for triple in (
        (annotation, RDF.type, oa.Annotation),
        (annotation, oa.motivatedBy, oa.identifying),
        (annotation, oa.hasBody, node[mention.entity]),
        (annotation, oa.hasTarget, target),
        (target, RDF.type, oa.SpecificResource),
        (target, oa.hasSource, node[mention.file]),
        (target, oa.hasSelector, position),
        (target, oa.hasSelector, quoted),
        (position, RDF.type, oa.TextPositionSelector),
        (position, oa.start, Literal(mention.start, datatype=XSD.nonNegativeInteger)),
        (position, oa.end, Literal(mention.end, datatype=XSD.nonNegativeInteger)),
        (quoted, RDF.type, oa.TextQuoteSelector),
        (quoted, oa.exact, Literal(mention.exact)),
    ):
        graph.add(triple)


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
    ontology = wikibase()
    schema = schema_org()
    graph = Graph()
    for prefix, space in (
        ("wikibase", ontology),
        ("prov", PROV),
        ("schema", schema),
        ("skos", SKOS),
        ("owl", OWL),
        ("oa", web_annotation()),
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
                graph.add((subject, RDF.type, ontology.Property))
                graph.add((subject, ontology.directClaim, direct[entity]))
                graph.add((subject, ontology.claim, claim[entity]))
                graph.add((subject, ontology.statementProperty, simple[entity]))
            case _:
                graph.add((subject, RDF.type, ontology.Item))
        label = store.label(entity)
        if label is not None:
            graph.add((subject, RDFS.label, Literal(label)))
        description = store.description(entity)
        if description is not None:
            graph.add((subject, schema.description, Literal(description)))
        for alias in store.aliases(entity):
            graph.add((subject, SKOS.altLabel, Literal(alias)))
        for statement in store.statements(entity):
            match statement.value:
                case EntityValue(id=pointed):
                    value = node[pointed]
                case scalar:
                    value = literal(scalar)
            statement_node = node[statement.id]
            graph.add((subject, direct[statement.property], value))
            graph.add((subject, claim[statement.property], statement_node))
            graph.add((statement_node, RDF.type, ontology.Statement))
            graph.add((statement_node, simple[statement.property], value))
            for reference in statement.references:
                graph.add((statement_node, PROV.wasDerivedFrom, node[reference]))
                used.add(reference)
    for entity, target in store.redirects():
        graph.add((node[entity], OWL.sameAs, node[target]))
    for mention in mentioned(store):
        annotated(graph, node, mention)
    for reference in store.references():
        if reference.id not in used:
            continue
        reference_node = node[reference.id]
        agent_node = node[f"agent/{reference.agent.kind}/{quote(reference.agent.name, safe='')}"]
        graph.add((reference_node, RDF.type, ontology.Reference))
        graph.add((reference_node, PROV.wasAttributedTo, agent_node))
        graph.add((reference_node, PROV.hadPrimarySource, URIRef(reference.material)))
        graph.add((agent_node, RDF.type, PROV[reference.agent.kind]))
        graph.add((agent_node, RDFS.label, Literal(reference.agent.name)))
    return graph


def main() -> None:
    match sys.argv[1:]:
        case []:
            try:
                store = opened(load_settings(DatabaseSettings))
            except BadSettings as error:
                sys.exit(str(error))
            try:
                sys.stdout.write(exported(store).serialize(format="turtle"))
            finally:
                store.close()
        case _:
            sys.exit(f"usage: data-atlas-export, with {get_variable_name('database')} set")


if __name__ == "__main__":
    main()
