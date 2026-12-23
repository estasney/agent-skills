from decimal import Decimal
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, PROV, SKOS

from agent_skills_mcp.atlas.entities import Entities
from agent_skills_mcp.atlas.ids import IdStore, Reference
from agent_skills_mcp.atlas.marks import AnnotatedMention, MarkStore
from agent_skills_mcp.atlas.records import (
    DateTimeValue,
    DecimalValue,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
)
from agent_skills_mcp.atlas.setting_store import SettingStore
from agent_skills_mcp.atlas.statements import StatementStore
from agent_skills_mcp.atlas.terms import TermStore


def build_wikibase_namespace() -> Namespace:
    return Namespace("http://wikiba.se/ontology#")


def build_schema_org_namespace() -> Namespace:
    return Namespace("http://schema.org/")


def build_web_annotation_namespace() -> Namespace:
    return Namespace("http://www.w3.org/ns/oa#")


def add_mention(graph: Graph, node: Namespace, mention: AnnotatedMention) -> None:
    oa = build_web_annotation_namespace()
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


def format_decimal(number: Decimal) -> str:
    shown = format(number, "f")
    return shown if "." in shown else f"{shown}.0"


def build_literal(value: StringValue | DecimalValue | DateTimeValue) -> Literal:
    match value:
        case StringValue(value=text):
            return Literal(text, datatype=XSD.string)
        case DecimalValue(value=number):
            return Literal(format_decimal(number), datatype=XSD.decimal, normalize=False)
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
        ("wikibase", build_wikibase_namespace()),
        ("prov", PROV),
        ("schema", build_schema_org_namespace()),
        ("skos", SKOS),
        ("owl", OWL),
        ("oa", build_web_annotation_namespace()),
        ("wd", spaces.node),
        ("wdt", spaces.direct),
        ("p", spaces.claim),
        ("ps", spaces.simple),
    ):
        graph.bind(prefix, space)


def add_kind(graph: Graph, spaces: Spaces, entity: EntityId) -> None:
    ontology = build_wikibase_namespace()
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
            value = build_literal(scalar)
    subject, statement_node = spaces.node[statement.subject], spaces.node[statement.id]
    graph.add((subject, spaces.direct[statement.property], value))
    graph.add((subject, spaces.claim[statement.property], statement_node))
    graph.add((statement_node, RDF.type, build_wikibase_namespace().Statement))
    graph.add((statement_node, spaces.simple[statement.property], value))
    for reference in statement.references:
        graph.add((statement_node, PROV.wasDerivedFrom, spaces.node[reference]))


def add_reference(graph: Graph, spaces: Spaces, reference: Reference) -> None:
    reference_node = spaces.node[reference.id]
    agent_node = spaces.node[f"agent/{reference.agent.kind}/{quote(reference.agent.name, safe='')}"]
    graph.add((reference_node, RDF.type, build_wikibase_namespace().Reference))
    graph.add((reference_node, PROV.wasAttributedTo, agent_node))
    graph.add((reference_node, PROV.hadPrimarySource, URIRef(reference.material)))
    graph.add((agent_node, RDF.type, PROV[reference.agent.kind]))
    graph.add((agent_node, RDFS.label, Literal(reference.agent.name)))


class Exporter:
    def __init__(
        self,
        settings: SettingStore,
        ids: IdStore,
        statements: StatementStore,
        terms: TermStore,
        entities: Entities,
        marks: MarkStore,
    ) -> None:
        self.settings = settings
        self.ids = ids
        self.statements = statements
        self.terms = terms
        self.entities = entities
        self.marks = marks

    def add_terms(self, graph: Graph, spaces: Spaces, entity: EntityId) -> None:
        subject = spaces.node[entity]
        label = self.terms.read_label(entity)
        if label is not None:
            graph.add((subject, RDFS.label, Literal(label)))
        description = self.terms.read_description(entity)
        if description is not None:
            graph.add((subject, build_schema_org_namespace().description, Literal(description)))
        for alias in self.terms.list_aliases(entity):
            graph.add((subject, SKOS.altLabel, Literal(alias)))

    def build_graph(self) -> Graph:
        spaces = Spaces(self.settings.require_setting("base"))
        graph = Graph()
        bind_prefixes(graph, spaces)
        used: set[str] = set()
        for entity in self.ids.list_entities():
            if self.entities.is_removed(entity):
                continue
            add_kind(graph, spaces, entity)
            self.add_terms(graph, spaces, entity)
            for statement in self.statements.list_statements(entity):
                add_statement(graph, spaces, statement)
                used |= statement.references
        for entity, target in self.terms.list_redirects():
            graph.add((spaces.node[entity], OWL.sameAs, spaces.node[target]))
        for mention in self.marks.list_annotated():
            add_mention(graph, spaces.node, mention)
        for reference in self.ids.list_references():
            if reference.id in used:
                add_reference(graph, spaces, reference)
        return graph
