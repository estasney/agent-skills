import json

from pydantic import BaseModel
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import DCTERMS, PROV, RDF, RDFS, SKOS

from data_atlas.settings import load
from data_atlas.store import Node, Quad, Term, Workspace, default, digest
from data_atlas.terms import adms_status, atlas, oa, reason, skill, urn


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


def plain_ask(kind: str, name: str) -> str:
    match kind:
        case "meaning":
            return f"What does {name} mean?"
        case "system":
            return f"Which system holds {name}?"
        case "tables":
            return f"Which tables hold {name}?"
        case "owner":
            return f"Who owns {name}?"
        case "access":
            return f"Who grants access to {name}?"
        case "origin":
            return f"Where does {name} come from?"
        case "rules":
            return f"Which rules apply to {name}?"
        case "unknown-name":
            return f"What is {name}?"
        case "no-time":
            return f"When was this said about {name}?"
        case "lost-input":
            return f"An input of {name} was withdrawn. Does {name} still hold?"
        case "unresolved":
            return f"A source leaves {name} open. What is it?"
        case "conflict":
            return f"Which value of {name} is right?"
        case "topic":
            return f"Which terms are {name} terms?"
        case "tie":
            return "Which tables or fields hold these meanings?"
        case other:
            return f"What is open about {name} ({other})?"


def lost_ask(made: str, gone: str) -> str:
    return (
        f"An input of {made or 'this fact'} was withdrawn: {gone or 'an input'}. Does {made or 'this fact'} still hold?"
    )


def resolved_state() -> URIRef:
    return atlas()["statement-state/resolved"]


def rejected_state() -> URIRef:
    return atlas()["statement-state/rejected"]


def closing() -> set[URIRef]:
    return {resolved_state(), rejected_state()}


def is_question(workspace: Workspace, annotation: Node) -> bool:
    return bool(workspace.quads(annotation, oa().motivatedBy, oa().questioning, None))


def graphs_of(workspace: Workspace, annotation: Term) -> set[Node]:
    match annotation:
        case URIRef() | BNode():
            return {g for _, _, _, g in workspace.quads(annotation, oa().motivatedBy, oa().questioning, None)}
        case _:
            return set()


def state_of(workspace: Workspace, annotation: Node) -> URIRef | None:
    return next(
        (
            state
            for graph in sorted(graphs_of(workspace, annotation), key=str)
            for state in (rejected_state(), resolved_state())
            if workspace.quads(graph, adms_status(), state, default())
        ),
        None,
    )


def moot(workspace: Workspace, annotation: Node) -> bool:
    targets = [target for _, _, target, _ in workspace.quads(annotation, oa().hasTarget, None, None)]
    return bool(targets) and all(
        isinstance(target, URIRef) and workspace.quads(target, PROV.wasInvalidatedBy, None, default())
        for target in targets
    )


def retraction(workspace: Workspace, annotation: Node) -> bool:
    return reason("lost-input") in [o for _, _, o, _ in workspace.quads(annotation, DCTERMS.type, None, None)] and any(
        workspace.quads(None, PROV.wasInvalidatedBy, None, target)
        for _, _, target, _ in workspace.quads(annotation, oa().hasTarget, None, None)
        if isinstance(target, URIRef)
    )


def is_open(workspace: Workspace, annotation: Node) -> bool:
    return (
        state_of(workspace, annotation) is None
        and not moot(workspace, annotation)
        and not retraction(workspace, annotation)
    )


def open_for(workspace: Workspace, subject: Term) -> URIRef | None:
    found = sorted(
        (
            annotation
            for annotation, _, _, _ in workspace.quads(None, DCTERMS.subject, subject, None)
            if isinstance(annotation, URIRef) and is_question(workspace, annotation) and is_open(workspace, annotation)
        ),
        key=str,
    )
    return found[0] if found else None


def conflict_open(workspace: Workspace, subject: Node) -> bool:
    return any(
        is_open(workspace, annotation)
        for annotation, _, _, _ in workspace.quads(None, DCTERMS.subject, subject, None)
        if is_question(workspace, annotation) and workspace.quads(annotation, DCTERMS.type, reason("conflict"), None)
    )


def open_targets(workspace: Workspace) -> set[Node]:
    return {
        target
        for annotation, _, _, _ in workspace.quads(None, oa().motivatedBy, oa().questioning, None)
        if is_open(workspace, annotation)
        for _, _, target, _ in workspace.quads(annotation, oa().hasTarget, None, None)
        if isinstance(target, URIRef | BNode)
    }


def grouped(workspace: Workspace, content: list[Quad]) -> dict[Node, URIRef]:
    asks = sorted({s for s, p, o, _ in content if p == oa().motivatedBy and o == oa().questioning}, key=str)
    found: dict[Node, URIRef] = {}
    match load(workspace).questions:
        case "one per sighting":
            return found
        case "one per unknown":
            for ask in asks:
                subjects = [o for s, p, o, _ in content if s == ask and p == DCTERMS.subject]
                existing = next(
                    (hit for subject in subjects if (hit := open_for(workspace, subject)) is not None), None
                )
                match existing:
                    case URIRef() if existing != ask:
                        found[ask] = existing
                    case _:
                        pass
            return found


def resolutions(workspace: Workspace, content: list[Quad]) -> list[Quad]:
    replies = {s for s, p, o, _ in content if p == oa().motivatedBy and o == oa().replying}
    settled = {(s, o) for s, p, o, _ in content if s in replies and p == adms_status() and o in closing()}
    return [
        (graph, adms_status(), state, default())
        for reply, state in sorted(settled, key=str)
        for _, _, question, _ in content
        if (reply, oa().hasTarget, question) in {(s, p, o) for s, p, o, _ in content}
        for graph in sorted(graphs_of(workspace, question), key=str)
    ]


def ask(workspace: Workspace, subject: Node, targets: list[Node], kinds: tuple[URIRef, ...]) -> None:
    match load(workspace).questions, open_for(workspace, subject):
        case "one per unknown", URIRef():
            return
        case _:
            pass
    key = digest(" ".join(sorted({str(subject), *(str(kind) for kind in kinds), *(str(target) for target in targets)})))
    graph = urn()[f"question:{key}"]
    annotation = urn()[f"node:{key[:32]}"]
    workspace.add(
        [
            (graph, PROV.wasAttributedTo, skill(), default()),
            (skill(), RDF.type, PROV.SoftwareAgent, default()),
            *((graph, PROV.wasDerivedFrom, target, default()) for target in sorted(set(targets), key=str)),
            (annotation, RDF.type, oa().Annotation, graph),
            (annotation, oa().motivatedBy, oa().questioning, graph),
            (annotation, DCTERMS.subject, subject, graph),
            *((annotation, DCTERMS.type, kind, graph) for kind in kinds),
            *((annotation, oa().hasTarget, target, graph) for target in sorted(set(targets), key=str)),
        ]
    )


def gather(workspace: Workspace, subject: Node, targets: list[Node], kind: URIRef) -> None:
    found = sorted(
        (
            annotation
            for annotation, _, _, _ in workspace.quads(None, DCTERMS.subject, subject, None)
            if is_question(workspace, annotation)
            and is_open(workspace, annotation)
            and workspace.quads(annotation, DCTERMS.type, kind, None)
        ),
        key=str,
    )
    match found, targets:
        case _, []:
            return
        case [], _:
            ask(workspace, subject, targets, (kind,))
        case [annotation, *_], _:
            workspace.add(
                [
                    quad
                    for graph in sorted(graphs_of(workspace, annotation), key=str)
                    for target in targets
                    for quad in (
                        (graph, PROV.wasDerivedFrom, target, default()),
                        (annotation, oa().hasTarget, target, graph),
                    )
                ]
            )
        case _:
            pass


class Group(BaseModel):
    subject: str | None
    labels: list[str]
    questions: list[str]
    sightings: int


def groups(workspace: Workspace) -> list[Group]:
    asks = {s for s, _, _, _ in workspace.quads(None, oa().motivatedBy, oa().questioning, None)}
    live = [ask for ask in asks if is_open(workspace, ask)]
    by_subject: dict[str | None, list[Node]] = {}
    for ask in sorted(live, key=str):
        subjects = [str(o) for _, _, o, _ in workspace.quads(ask, DCTERMS.subject, None, None)] or [None]
        by_subject.setdefault(subjects[0], []).append(ask)
    return [
        Group(
            subject=subject,
            labels=sorted(
                {
                    str(o)
                    for predicate in (RDFS.label, SKOS.prefLabel)
                    for _, _, o, _ in workspace.quads(URIRef(subject), predicate, None, None)
                }
            )
            if subject
            else [],
            questions=[str(ask) for ask in members],
            sightings=len({o for ask in members for _, _, o, _ in workspace.quads(ask, oa().hasTarget, None, None)}),
        )
        for subject, members in by_subject.items()
    ]


def surface(workspace: Workspace, *, asked: bool = False) -> list[Group]:
    path = workspace.root / "surfaced.json"
    seen: dict[str, int] = json.loads(path.read_text()) if path.is_file() else {}
    current = groups(workspace)
    fresh = [group for group in current if seen.get(str(group.subject)) != group.sightings]
    path.write_text(json.dumps({**seen, **{str(group.subject): group.sightings for group in current}}))
    match asked, load(workspace).surfacing:
        case True, _:
            return current
        case False, "on request":
            return []
        case False, _:
            return fresh
