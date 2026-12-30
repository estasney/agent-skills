import asyncio
import sys
from pathlib import Path
from typing import assert_never

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, SDO, SKOS
from sqlalchemy import select
from sqlalchemy.orm import Session
from uncalled_for import without_dependencies

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep
from agent_skills_mcp.atlas.sessions import get_engine
from agent_skills_mcp.atlas.settings import Settings, migrate_database
from agent_skills_mcp.atlas.tables.entities import Entity, FileLink
from agent_skills_mcp.atlas.tables.files import Content, File
from agent_skills_mcp.atlas.tables.quotes import Quote
from agent_skills_mcp.atlas.tables.ranges import Mention, Range


def build_rdf_graph(session: Session, settings: Settings) -> Graph:
    """The database as RDF: the entities, the files, and each quote of a mention as an annotation."""
    atlas = Namespace(settings.rdf_base)
    oa = Namespace("http://www.w3.org/ns/oa#")
    graph = Graph()
    for prefix, space in (("atlas", atlas), ("oa", oa), ("owl", OWL), ("schema", SDO), ("skos", SKOS)):
        graph.bind(prefix, space)

    for entity in session.scalars(select(Entity)):
        node = atlas[entity.id]
        match entity.merged_into:
            case None:
                graph.add((node, RDFS.label, Literal(entity.label)))
                graph.add((node, SDO.description, Literal(entity.description)))
                for alias in entity.aliases:
                    graph.add((node, SKOS.altLabel, Literal(alias)))
            case Entity(id=target):
                graph.add((node, OWL.sameAs, atlas[target]))
            case _ as never:
                assert_never(never)

    for file in session.scalars(select(File)):
        node = URIRef(Path(file.path).as_uri())
        graph.add((node, RDF.type, SDO.DigitalDocument))
        graph.add((node, SDO.sha256, Literal(file.hash)))

    for link in session.scalars(select(FileLink)):
        graph.add((URIRef(Path(link.file.path).as_uri()), SDO.about, atlas[link.entity_id]))

    resolved = (
        select(Quote, Content.text_between(Quote.start, Quote.stop), Entity.id, File.path)
        .join_from(Quote, Mention)
        .join(Range)
        .join(Content)
        .join(File)
        .join(Mention.entity)
    )
    for quote, exact_text, entity, path in session.execute(resolved):
        annotation = atlas[f"mention/{quote.mention_id}/{quote.start}"]
        target = atlas[f"mention/{quote.mention_id}/{quote.start}/target"]
        position = atlas[f"mention/{quote.mention_id}/{quote.start}/position"]
        exact = atlas[f"mention/{quote.mention_id}/{quote.start}/quote"]
        graph.add((annotation, RDF.type, oa.Annotation))
        graph.add((annotation, oa.motivatedBy, oa.identifying))
        graph.add((annotation, oa.hasBody, atlas[entity]))
        graph.add((annotation, oa.hasTarget, target))
        graph.add((target, RDF.type, oa.SpecificResource))
        graph.add((target, oa.hasSource, URIRef(Path(path).as_uri())))
        graph.add((target, oa.hasSelector, position))
        graph.add((target, oa.hasSelector, exact))
        graph.add((position, RDF.type, oa.TextPositionSelector))
        graph.add((position, oa.start, Literal(quote.start, datatype=XSD.nonNegativeInteger)))
        graph.add((position, oa.end, Literal(quote.stop, datatype=XSD.nonNegativeInteger)))
        graph.add((exact, RDF.type, oa.TextQuoteSelector))
        graph.add((exact, oa.exact, Literal(exact_text)))
    return graph


def export_turtle(session: Session = SessionDep, settings: Settings = GetSettingsDep) -> None:
    """Write the database of the settings to standard output as Turtle in UTF-8."""
    sys.stdout.buffer.write(build_rdf_graph(session, settings).serialize(format="turtle", encoding="utf-8"))


if __name__ == "__main__":
    migrate_database(get_engine())
    # `without_dependencies` resolves the dependencies of the function, as the server does for a tool.
    asyncio.run(without_dependencies(export_turtle)())
