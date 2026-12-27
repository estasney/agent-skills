import sys
from pathlib import Path
from typing import assert_never

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, SDO, SKOS
from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps.base import GetSettingsDep, SessionDep, run_command
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables.entities import Entity, File
from agent_skills_mcp.atlas.tables.ranges import Item, Mention, Range


def build_rdf_graph(session: Session, settings: Settings) -> Graph:
    """The database as RDF: each entity with its names, each file with its content hash, each mention as an annotation."""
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
        if file.entity_id is not None:
            graph.add((node, SDO.about, atlas[file.entity_id]))

    decided = select(Mention, Entity.id, File.path).join_from(Mention, Item).join(Range).join(File).join(Item.entity)
    for mention, entity, path in session.execute(decided):
        annotation = atlas[f"mention/{mention.item_id}/{mention.start}"]
        target = atlas[f"mention/{mention.item_id}/{mention.start}/target"]
        position = atlas[f"mention/{mention.item_id}/{mention.start}/position"]
        quote = atlas[f"mention/{mention.item_id}/{mention.start}/quote"]
        graph.add((annotation, RDF.type, oa.Annotation))
        graph.add((annotation, oa.motivatedBy, oa.identifying))
        graph.add((annotation, oa.hasBody, atlas[entity]))
        graph.add((annotation, oa.hasTarget, target))
        graph.add((target, RDF.type, oa.SpecificResource))
        graph.add((target, oa.hasSource, URIRef(Path(path).as_uri())))
        graph.add((target, oa.hasSelector, position))
        graph.add((target, oa.hasSelector, quote))
        graph.add((position, RDF.type, oa.TextPositionSelector))
        graph.add((position, oa.start, Literal(mention.start, datatype=XSD.nonNegativeInteger)))
        graph.add((position, oa.end, Literal(mention.stop, datatype=XSD.nonNegativeInteger)))
        graph.add((quote, RDF.type, oa.TextQuoteSelector))
        graph.add((quote, oa.exact, Literal(mention.quote)))
    return graph


def export_turtle(session: Session = SessionDep, settings: Settings = GetSettingsDep) -> None:
    """Write the database of the settings to standard output as Turtle in UTF-8."""
    sys.stdout.buffer.write(build_rdf_graph(session, settings).serialize(format="turtle", encoding="utf-8"))


if __name__ == "__main__":
    run_command(export_turtle)
