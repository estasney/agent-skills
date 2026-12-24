from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from rdflib import RDF, RDFS, XSD, Graph, Literal, URIRef
from rdflib.namespace import OWL, PROV, SKOS
from sqlalchemy import Connection, NotNullable, Nullable, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.entities.search import Terms, read_terms
from agent_skills_mcp.atlas.export.terms import Property, Spaces
from agent_skills_mcp.atlas.models.changes import Agent, Body, Created, KindChanged, Rehashed, Tagged
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.models.inventory import Kind
from agent_skills_mcp.atlas.queries.places import join_places


@dataclass(frozen=True)
class Author:
    agent: Agent
    at: datetime | None


@dataclass(frozen=True)
class Place:
    mention: int
    entity: int
    file: int
    start: int
    stop: int
    quote: str


type Authors = dict[tuple[int, Property], Author]


def build_graph(connection: Connection) -> Graph:
    spaces = Spaces(connection.scalars(select(orm.Setting.value).where(orm.Setting.name == "base")).one())
    graph = Graph()
    spaces.bind_prefixes(graph)
    for used in Property:
        add_property(graph, spaces, used)
    for kind in Kind:
        add_class(graph, spaces, kind)
    add_entities(graph, spaces, connection)
    add_files(graph, spaces, connection)
    add_mentions(graph, spaces, connection)
    return graph


def add_property(graph: Graph, spaces: Spaces, used: Property) -> None:
    node = spaces.node[used.value.id]
    graph.add((node, RDF.type, spaces.wikibase.Property))
    graph.add((node, RDFS.label, Literal(used.value.label)))
    graph.add((node, spaces.wikibase.directClaim, spaces.direct[used.value.id]))
    graph.add((node, spaces.wikibase.claim, spaces.claim[used.value.id]))
    graph.add((node, spaces.wikibase.statementProperty, spaces.simple[used.value.id]))


def add_class(graph: Graph, spaces: Spaces, kind: Kind) -> None:
    node = spaces.node[kind]
    graph.add((node, RDF.type, spaces.wikibase.Item))
    graph.add((node, RDFS.label, Literal(kind.value)))


def add_entities(graph: Graph, spaces: Spaces, connection: Connection) -> None:
    targets = dict(connection.execute(select(orm.Entity.id, orm.Entity.merged_into).order_by(orm.Entity.id)).all())
    terms = read_terms(connection, [entity for entity, target in targets.items() if target is None])
    for entity, target in targets.items():
        node = spaces.node[Letter.ENTITY.format_id(entity)]
        match target:
            case None:
                add_terms(graph, spaces, node, terms[entity])
            case kept:
                graph.add((node, OWL.sameAs, spaces.node[Letter.ENTITY.format_id(kept)]))


def add_terms(graph: Graph, spaces: Spaces, node: URIRef, terms: Terms) -> None:
    graph.add((node, RDF.type, spaces.wikibase.Item))
    graph.add((node, RDFS.label, Literal(terms.label)))
    graph.add((node, spaces.schema_org.description, Literal(terms.description)))
    for alias in terms.aliases:
        graph.add((node, SKOS.altLabel, Literal(alias)))


def add_files(graph: Graph, spaces: Spaces, connection: Connection) -> None:
    authors = read_authors(connection)
    files = connection.execute(
        select(
            orm.File.entity,
            orm.File.path,
            orm.File.kind,
            orm.File.reason,
            Nullable(orm.Version.hash),
            Nullable(orm.Survey.location),
        )
        .outerjoin(orm.Version, orm.Version.id == orm.File.version)
        .outerjoin(orm.Survey, orm.Survey.location == orm.File.path)
        .order_by(orm.File.entity)
    ).all()
    entities = {Path(row.path): row.entity for row in files}
    for row in files:
        path = Path(row.path)
        folder = entities.get(path.parent) if path != path.parent else None
        facts: dict[Property, URIRef | Literal | None] = {
            Property.INSTANCE_OF: spaces.node[row.kind],
            Property.PART_OF: None if folder is None else spaces.node[Letter.ENTITY.format_id(folder)],
            Property.PATH: build_text(row.path),
            Property.CONTENT_HASH: build_text(row.hash),
            Property.LOCATION: None if row.location is None else build_text(path.as_uri()),
            Property.INVENTORY_REASON: build_text(row.reason),
        }
        for used, value in facts.items():
            if value is not None:
                add_fact(graph, spaces, row.entity, path, used, value, authors[row.entity, used])


def build_text(value: str | None) -> Literal | None:
    return None if value is None else Literal(str(value), datatype=XSD.string)


def read_authors(connection: Connection) -> Authors:
    return {
        (entity, used): Author(agent=agent, at=set_at)
        for entity, agent, at, body in connection.execute(
            select(orm.Change.entity, orm.Change.agent, orm.Change.at, orm.Change.body)
            .join(orm.File, orm.File.entity == orm.Change.entity)
            .order_by(orm.Change.number)
        )
        for used, set_at in list_set_times(body, at).items()
    }


def list_set_times(body: Body, at: datetime) -> dict[Property, datetime | None]:
    match body:
        case Created():
            return {
                Property.INSTANCE_OF: at,
                Property.PART_OF: None,
                Property.PATH: at,
                Property.CONTENT_HASH: at,
                Property.LOCATION: None,
            }
        case KindChanged():
            return {Property.INSTANCE_OF: at, Property.CONTENT_HASH: at}
        case Rehashed():
            return {Property.CONTENT_HASH: at}
        case Tagged():
            return {Property.INVENTORY_REASON: at}
        case _:
            return {}


def add_fact(
    graph: Graph,
    spaces: Spaces,
    file: int,
    path: Path,
    used: Property,
    value: URIRef | Literal,
    author: Author,
) -> None:
    entity = Letter.ENTITY.format_id(file)
    prop = used.value.id
    subject = spaces.node[entity]
    statement = spaces.node[f"statement/{entity}/{prop}"]
    agent = spaces.node[f"agent/{author.agent.kind}/{quote(author.agent.name, safe='')}"]
    reference = spaces.node[f"reference/{entity}/{author.agent.kind}/{quote(author.agent.name, safe='')}"]
    for triple in (
        (subject, spaces.direct[prop], value),
        (subject, spaces.claim[prop], statement),
        (statement, RDF.type, spaces.wikibase.Statement),
        (statement, spaces.simple[prop], value),
        (statement, PROV.wasDerivedFrom, reference),
        (reference, RDF.type, spaces.wikibase.Reference),
        (reference, PROV.wasAttributedTo, agent),
        (reference, PROV.hadPrimarySource, URIRef(path.as_uri())),
        (agent, RDF.type, PROV[author.agent.kind]),
        (agent, RDFS.label, Literal(author.agent.name)),
    ):
        graph.add(triple)
    if author.at is not None:
        graph.add(
            (statement, PROV.generatedAtTime, Literal(author.at.isoformat(), datatype=XSD.dateTime, normalize=False))
        )


def add_mentions(graph: Graph, spaces: Spaces, connection: Connection) -> None:
    for mention, entity, file, start, stop, exact in connection.execute(
        select(
            orm.Mention.id,
            NotNullable(orm.Item.entity),
            orm.Version.file,
            orm.Mention.start,
            orm.Mention.stop,
            orm.Mention.quote,
        )
        .select_from(join_places())
        .join(orm.Chunk, orm.Chunk.id == orm.Item.chunk)
        .join(orm.Version, orm.Version.id == orm.Chunk.version)
        .where(orm.Item.entity.is_not(None))
        .order_by(orm.Mention.id)
    ):
        add_mention(graph, spaces, Place(mention, entity, file, start, stop, exact))


def add_mention(graph: Graph, spaces: Spaces, place: Place) -> None:
    oa = spaces.annotation
    annotation = spaces.node[f"mention/{place.mention}"]
    target = spaces.node[f"mention/{place.mention}/target"]
    position = spaces.node[f"mention/{place.mention}/position"]
    quoted = spaces.node[f"mention/{place.mention}/quote"]
    for triple in (
        (annotation, RDF.type, oa.Annotation),
        (annotation, oa.motivatedBy, oa.identifying),
        (annotation, oa.hasBody, spaces.node[Letter.ENTITY.format_id(place.entity)]),
        (annotation, oa.hasTarget, target),
        (target, RDF.type, oa.SpecificResource),
        (target, oa.hasSource, spaces.node[Letter.ENTITY.format_id(place.file)]),
        (target, oa.hasSelector, position),
        (target, oa.hasSelector, quoted),
        (position, RDF.type, oa.TextPositionSelector),
        (position, oa.start, Literal(place.start, datatype=XSD.nonNegativeInteger)),
        (position, oa.end, Literal(place.stop, datatype=XSD.nonNegativeInteger)),
        (quoted, RDF.type, oa.TextQuoteSelector),
        (quoted, oa.exact, Literal(place.quote)),
    ):
        graph.add(triple)
