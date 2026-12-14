from pydantic import BaseModel
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import DCTERMS, RDFS, SKOS

from data_atlas.answer import Reader, Related, ordering, unique, without_copies
from data_atlas.questions import Group
from data_atlas.settings import load
from data_atlas.store import Node, Term, Workspace
from data_atlas.terms import atlas, oa, reason_labels


class Ask(BaseModel):
    kind: str
    ask: str
    values: list[Related] = []


class Asked(BaseModel):
    subject: str | None
    labels: list[str]
    questions: list[str]
    sightings: int
    kind: str
    ask: str
    values: list[Related] = []
    asks: list[Ask] = []


def notation(workspace: Workspace, kind: Term) -> str:
    match kind:
        case Literal():
            return str(kind)
        case URIRef():
            found = sorted(str(o) for _, _, o, _ in workspace.quads(kind, SKOS.notation, None, None))
            return found[0] if found else str(kind).rstrip("/").rsplit("/", 1)[-1]
        case BNode():
            found = sorted(str(o) for _, _, o, _ in workspace.quads(kind, SKOS.notation, None, None))
            return found[0] if found else "open"


def kinds_of(workspace: Workspace, annotation: Node) -> tuple[list[str], bool]:
    found = [o for _, _, o, _ in workspace.quads(annotation, DCTERMS.type, None, None)]
    parts = str(atlas()["profile-part/"])
    missing = atlas()["question-reason/missing"] in found
    named = sorted(
        {
            notation(workspace, kind)
            for kind in found
            if not (missing and kind == atlas()["question-reason/missing"])
            and not (not missing and str(kind).startswith(parts))
        }
    )
    return named or ["open"], missing


def competing(reader: Reader, subject: Node, targets: list[Node]) -> list[Related]:
    said = {
        target: [
            str(o)
            for _, p, o, _ in reader.workspace.quads(subject, None, None, target)
            if isinstance(o, Literal) and p != RDFS.label
        ]
        or [str(o) for _, _, o, _ in reader.workspace.quads(subject, RDFS.label, None, target)]
        for target in targets
    }
    shared = {
        value
        for values in said.values()
        for value in values
        if len(said) > 1 and all(value in other for other in said.values())
    }
    order = ordering(reader, load(reader.workspace).policy)
    values = sorted({value for found in said.values() for value in found if value not in shared})
    ranked = sorted(
        values,
        key=lambda value: order(subject, [target for target, found in said.items() if value in found]),
        reverse=True,
    )
    return [
        Related(
            value=value,
            sources=without_copies(
                [
                    entry
                    for target, values in said.items()
                    if value in values
                    for entry in reader.entries(target, subject)
                ]
            ),
        )
        for value in ranked
    ]


def tagged(reader: Reader, subject: Node, targets: list[Node]) -> list[Related]:
    terms = {
        term: [statement for statement in targets if (term, DCTERMS.subject, subject) in found]
        for statement in targets
        for found in [{(s, p, o) for s, p, o, _ in reader.workspace.quads(None, DCTERMS.subject, subject, statement)}]
        for term, _, _ in found
    }
    return [
        Related(
            value=reader.label(term) or str(term),
            sources=without_copies([entry for statement in statements for entry in reader.entries(statement, term)]),
        )
        for term, statements in sorted(terms.items(), key=lambda item: reader.label(item[0]) or str(item[0]))
    ]


def topical(name: str, values: list[Related]) -> str:
    first = [value.value for value in values[:5]]
    more = ", …" if len(values) > len(first) else ""
    return f"Are these {len(values)} terms {name} terms? {', '.join(first)}{more}"


def shown(values: list[Related]) -> str:
    return " | ".join(
        f"{value.value} [{', '.join(unique(found for source in value.sources for found in [source.who or source.source] if found))}]"
        for value in values
    )


def phrased(name: str, kind: str, body: str | None, values: list[Related], *, missing: bool) -> str:
    labels = reason_labels()
    match body, missing:
        case str(), _:
            head = body
        case None, True:
            head = f"{name}: {labels.get('missing', 'missing')} {kind}"
        case None, False:
            head = f"{name}: {labels.get(kind, kind)}"
    return f"{head}: {shown(values)}" if values else head


def asks_of(reader: Reader, subject: Node | None, question: str) -> list[Ask]:
    workspace = reader.workspace
    annotation = URIRef(question)
    kinds, missing = kinds_of(workspace, annotation)
    body = next((str(o) for _, _, o, _ in workspace.quads(annotation, oa().bodyValue, None, None)), None)
    targets: list[Node] = [
        o for _, _, o, _ in workspace.quads(annotation, oa().hasTarget, None, None) if isinstance(o, URIRef)
    ]
    name = (reader.label(subject) if subject is not None else None) or ""
    return [
        Ask(
            kind=kind,
            ask=topical(name, values)
            if kind == "topic" and body is None
            else phrased(name, kind, body, values, missing=missing),
            values=values,
        )
        for kind in kinds
        for values in [
            competing(reader, subject, targets)
            if kind == "conflict" and subject is not None
            else tagged(reader, subject, targets)
            if kind == "topic" and subject is not None
            else []
        ]
    ]


def described(workspace: Workspace, groups: list[Group]) -> list[Asked]:
    reader = Reader(workspace, None, load(workspace).authority)
    return [
        Asked(
            **group.model_dump(),
            kind=", ".join(unique(ask.kind for ask in asks)),
            ask="; ".join(unique(ask.ask for ask in asks)),
            values=[value for ask in asks for value in ask.values],
            asks=asks,
        )
        for group in groups
        for subject in [URIRef(group.subject) if group.subject else None]
        for asks in [[ask for question in group.questions for ask in asks_of(reader, subject, question)]]
    ]
