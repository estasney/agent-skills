from pydantic import BaseModel
from rdflib import Literal, URIRef
from rdflib.namespace import RDF

from data_atlas.answer import Reader
from data_atlas.changes import kind_of
from data_atlas.store import Node, Term, Workspace


class Said(BaseModel):
    id: str
    says: list[str] = []
    quotes: list[str] = []
    by_skill: bool = False


class Thing(BaseModel):
    id: str
    label: str | None
    types: list[str] = []
    statements: list[Said] = []


class Found(BaseModel):
    name: str
    things: list[Thing] = []


def local(term: URIRef) -> str:
    return str(term).rstrip("/#").rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def shown(reader: Reader, term: Term) -> str:
    match term:
        case Literal():
            words = " ".join(str(term).split())
            return words if len(words) <= 80 else f"{words[:77]}..."
        case URIRef() if kind_of(term) == "other" and (label := reader.qualified(term)):
            return label
        case URIRef():
            return str(term)
        case _:
            return str(term)


def matches(reader: Reader, name: str) -> list[Node]:
    wanted = " ".join(name.split()).casefold()
    named = reader.nodes(name)
    qualified = [
        subject
        for subject in reader.labels
        if subject not in named
        and any(part.strip().casefold() == wanted for part in (reader.qualified(subject) or "").split("|"))
    ]
    return sorted([*named, *qualified], key=str)


def said(reader: Reader, subject: Node, statement: Node) -> Said:
    quads = reader.workspace.quads(subject, None, None, statement)
    return Said(
        id=str(statement),
        says=sorted({f"{local(p)} {shown(reader, o)}" for _, p, o, _ in quads if p != RDF.type}),
        quotes=sorted({quote for _, quote in reader.evidence(statement)}),
        by_skill=reader.by_skill(statement),
    )


def find(workspace: Workspace, name: str) -> Found:
    reader = Reader(workspace, None)
    return Found(
        name=name,
        things=[
            Thing(
                id=str(subject),
                label=reader.qualified(subject),
                types=sorted({local(o) for o in reader.objects(subject, RDF.type) if isinstance(o, URIRef)}),
                statements=[said(reader, subject, statement) for statement in reader.about(subject)],
            )
            for subject in matches(reader, name)
        ],
    )
