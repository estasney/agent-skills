from decimal import Decimal
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, PROV, SKOS

from data_atlas.database import Database
from data_atlas.entities import Entities
from data_atlas.log import Log, Reference
from data_atlas.records import (
    Closed,
    DateTimeValue,
    DecimalValue,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
)
from data_atlas.rows import number, rows, text
from data_atlas.statements import StatementStore
from data_atlas.terms import TermStore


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


class Spaces:
    def __init__(self, base: str) -> None:
        self.node = Namespace(base)
        self.direct = Namespace(f"{base}prop/direct/")
        self.claim = Namespace(f"{base}prop/")
        self.simple = Namespace(f"{base}prop/statement/")


def bind_prefixes(graph: Graph, spaces: Spaces) -> None:
    for prefix, space in (
        ("wikibase", wikibase()),
        ("prov", PROV),
        ("schema", schema_org()),
        ("skos", SKOS),
        ("owl", OWL),
        ("oa", web_annotation()),
        ("wd", spaces.node),
        ("wdt", spaces.direct),
        ("p", spaces.claim),
        ("ps", spaces.simple),
    ):
        graph.bind(prefix, space)


def add_kind(graph: Graph, spaces: Spaces, entity: EntityId) -> None:
    ontology = wikibase()
    subject = spaces.node[entity]
    match entity[0]:
        case "P":
            graph.add((subject, RDF.type, ontology.Property))
            graph.add((subject, ontology.directClaim, spaces.direct[entity]))
            graph.add((subject, ontology.claim, spaces.claim[entity]))
            graph.add((subject, ontology.statementProperty, spaces.simple[entity]))
        case _:
            graph.add((subject, RDF.type, ontology.Item))


def add_statement(graph: Graph, spaces: Spaces, statement: Statement) -> None:
    match statement.value:
        case EntityValue(id=pointed):
            value = spaces.node[pointed]
        case scalar:
            value = literal(scalar)
    subject, statement_node = spaces.node[statement.subject], spaces.node[statement.id]
    graph.add((subject, spaces.direct[statement.property], value))
    graph.add((subject, spaces.claim[statement.property], statement_node))
    graph.add((statement_node, RDF.type, wikibase().Statement))
    graph.add((statement_node, spaces.simple[statement.property], value))
    for reference in statement.references:
        graph.add((statement_node, PROV.wasDerivedFrom, spaces.node[reference]))


def add_reference(graph: Graph, spaces: Spaces, reference: Reference) -> None:
    reference_node = spaces.node[reference.id]
    agent_node = spaces.node[f"agent/{reference.agent.kind}/{quote(reference.agent.name, safe='')}"]
    graph.add((reference_node, RDF.type, wikibase().Reference))
    graph.add((reference_node, PROV.wasAttributedTo, agent_node))
    graph.add((reference_node, PROV.hadPrimarySource, URIRef(reference.material)))
    graph.add((agent_node, RDF.type, PROV[reference.agent.kind]))
    graph.add((agent_node, RDFS.label, Literal(reference.agent.name)))


class Exporter:
    def __init__(
        self, database: Database, log: Log, statements: StatementStore, terms: TermStore, entities: Entities
    ) -> None:
        self.database = database
        self.log = log
        self.statements = statements
        self.terms = terms
        self.entities = entities

    def mentioned(self) -> list[Mentioned]:
        if not rows(
            self.database.connection, "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'annotation'"
        ):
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
                self.database.connection,
                "SELECT m.annotation, m.entity, a.file, a.start, a.stop, a.exact FROM entity_mention m "
                "JOIN annotation a ON a.id = m.annotation ORDER BY m.annotation",
            )
        ]

    def add_terms(self, graph: Graph, spaces: Spaces, entity: EntityId) -> None:
        subject = spaces.node[entity]
        label = self.terms.label(entity)
        if label is not None:
            graph.add((subject, RDFS.label, Literal(label)))
        description = self.terms.description(entity)
        if description is not None:
            graph.add((subject, schema_org().description, Literal(description)))
        for alias in self.terms.aliases(entity):
            graph.add((subject, SKOS.altLabel, Literal(alias)))

    def exported(self) -> Graph:
        spaces = Spaces(self.database.base)
        graph = Graph()
        bind_prefixes(graph, spaces)
        used: set[str] = set()
        for entity in self.log.entities():
            if self.entities.removed(entity):
                continue
            add_kind(graph, spaces, entity)
            self.add_terms(graph, spaces, entity)
            for statement in self.statements.statements(entity):
                add_statement(graph, spaces, statement)
                used |= statement.references
        for entity, target in self.terms.redirects():
            graph.add((spaces.node[entity], OWL.sameAs, spaces.node[target]))
        for mention in self.mentioned():
            annotated(graph, spaces.node, mention)
        for reference in self.log.references():
            if reference.id in used:
                add_reference(graph, spaces, reference)
        return graph
