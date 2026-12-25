import sys
from pathlib import Path

from rdflib import RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, SDO, SKOS
from sqlalchemy import select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.deps import ReadSettingsDep, run_command
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tables import Entity, File, Item, Mention


def build_graph(session: Session) -> Graph:
    """The database as RDF: each entity with its names, each file with its content hash, each mention as an annotation."""
    atlas = Namespace("urn:data-atlas:")
    oa = Namespace("http://www.w3.org/ns/oa#")
    graph = Graph()
    for prefix, space in (("atlas", atlas), ("oa", oa), ("owl", OWL), ("schema", SDO), ("skos", SKOS)):
        graph.bind(prefix, space)

    for entity in session.scalars(select(Entity).order_by(Entity.id)):
        node = atlas[f"Q{entity.id}"]
        graph.add((node, RDFS.label, Literal(entity.label)))
        graph.add((node, SDO.description, Literal(entity.description)))
        for alias in entity.aliases:
            graph.add((node, SKOS.altLabel, Literal(alias)))
        if entity.merged_into is not None:
            graph.add((node, OWL.sameAs, atlas[f"Q{entity.merged_into.id}"]))

    for file in session.scalars(select(File).order_by(File.entity_id)):
        node = atlas[f"Q{file.entity_id}"]
        graph.add((node, RDF.type, SDO.DigitalDocument))
        graph.add((node, SDO.url, URIRef(Path(file.path).as_uri())))
        graph.add((node, SDO.sha256, Literal(file.hash)))
        if file.reason is not None:
            graph.add((node, SDO.genre, Literal(file.reason.value)))

    decided = select(Mention, Item).join(Item).where(Item.entity_id.is_not(None)).order_by(Mention.id)
    for mention, item in session.execute(decided):
        annotation = atlas[f"mention/{mention.id}"]
        target = atlas[f"mention/{mention.id}/target"]
        position = atlas[f"mention/{mention.id}/position"]
        quote = atlas[f"mention/{mention.id}/quote"]
        graph.add((annotation, RDF.type, oa.Annotation))
        graph.add((annotation, oa.motivatedBy, oa.identifying))
        graph.add((annotation, oa.hasBody, atlas[f"Q{item.entity_id}"]))
        graph.add((annotation, oa.hasTarget, target))
        graph.add((target, RDF.type, oa.SpecificResource))
        graph.add((target, oa.hasSource, atlas[f"Q{item.range.file_id}"]))
        graph.add((target, oa.hasSelector, position))
        graph.add((target, oa.hasSelector, quote))
        graph.add((position, RDF.type, oa.TextPositionSelector))
        graph.add((position, oa.start, Literal(mention.start, datatype=XSD.nonNegativeInteger)))
        graph.add((position, oa.end, Literal(mention.stop, datatype=XSD.nonNegativeInteger)))
        graph.add((quote, RDF.type, oa.TextQuoteSelector))
        graph.add((quote, oa.exact, Literal(mention.quote)))
    return graph


def export_turtle(settings: Settings = ReadSettingsDep) -> None:
    """Write the database of the settings to standard output as Turtle in UTF-8."""
    with Session(settings.get_engine()) as session:
        sys.stdout.buffer.write(build_graph(session).serialize(format="turtle", encoding="utf-8"))


if __name__ == "__main__":
    run_command(export_turtle)
