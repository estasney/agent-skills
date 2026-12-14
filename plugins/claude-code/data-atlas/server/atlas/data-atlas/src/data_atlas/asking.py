from pydantic import BaseModel
from rdflib import Literal, URIRef
from rdflib.namespace import DCTERMS, RDFS

from data_atlas.answer import (
    Reader,
    Related,
    candidates,
    held,
    ordering,
    said_by,
    tied,
    unique,
    unlinked,
    without_copies,
)
from data_atlas.questions import Group, kinds_of, lost_ask, plain_ask
from data_atlas.settings import load
from data_atlas.store import Node, Workspace
from data_atlas.terms import oa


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


def competing(reader: Reader, subject: Node, asked: list[Node]) -> list[Related]:
    kept = {
        p
        for target in asked
        for _, p, o, _ in reader.workspace.quads(subject, None, None, target)
        if isinstance(o, Literal) and p != RDFS.label
    }
    targets = unique(
        [
            *asked,
            *(
                statement
                for statement in reader.about(subject)
                if any(
                    isinstance(o, Literal)
                    for p in kept
                    for _, _, o, _ in reader.workspace.quads(subject, p, None, statement)
                )
            ),
        ]
    )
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
    terms: dict[Node, list[Node]] = {}
    for statement in targets:
        if not reader.current(statement):
            continue
        for term, _, _, _ in reader.workspace.quads(None, DCTERMS.subject, subject, statement):
            terms.setdefault(term, []).append(statement)
    return [
        Related(
            value=reader.label(term) or str(term),
            sources=without_copies([entry for statement in statements for entry in reader.entries(statement, term)]),
        )
        for term, statements in sorted(terms.items(), key=lambda item: reader.label(item[0]) or str(item[0]))
    ]


def topical(name: str, values: list[Related]) -> str:
    if len(values) == 1:
        return f"Is {values[0].value} a {name} term?"
    first = [value.value for value in values[:5]]
    more = ", …" if len(values) > len(first) else ""
    return f"Are these {len(values)} terms {name} terms? {', '.join(first)}{more}"


def shown(values: list[Related]) -> str:
    return " | ".join(f"{value.value} [{said_by(value.sources)}]" for value in values)


def phrased(name: str, kind: str, body: str | None, values: list[Related]) -> str:
    head = body if body is not None else plain_ask(kind, name)
    return f"{head} {shown(values)}" if values else head


def origin(reader: Reader, subject: Node, name: str, body: str | None) -> Ask:
    values = candidates(reader, subject)
    head = body if body is not None else plain_ask("origin", name)
    return Ask(kind="origin", ask=f"{head} {unlinked([value.value for value in values], 3)}".strip(), values=values)


def asks_of(reader: Reader, subject: Node | None, question: str) -> list[Ask]:
    workspace = reader.workspace
    annotation = URIRef(question)
    kinds, _ = kinds_of(workspace, annotation)
    body = next((str(o) for _, _, o, _ in workspace.quads(annotation, oa().bodyValue, None, None)), None)
    targets: list[Node] = [
        o for _, _, o, _ in workspace.quads(annotation, oa().hasTarget, None, None) if isinstance(o, URIRef)
    ]
    name = (reader.qualified(subject) if subject is not None else None) or ""
    return [
        origin(reader, subject, name, body)
        if kind == "origin" and subject is not None
        else Ask(
            kind=kind,
            ask=topical(name, values)
            if kind == "topic" and body is None
            else held(values)
            if kind == "tie" and body is None
            else lost_ask(*reader.lost_names(annotation))
            if kind == "lost-input" and body is None
            else phrased(name, kind, body, values),
            values=values,
        )
        for kind in kinds
        for values in [
            competing(reader, subject, targets)
            if kind == "conflict" and subject is not None
            else tagged(reader, subject, targets)
            if kind == "topic" and subject is not None
            else tied(reader, targets)
            if kind == "tie"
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
