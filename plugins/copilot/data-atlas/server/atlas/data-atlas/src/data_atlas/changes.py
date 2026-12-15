from rdflib import URIRef
from rdflib.namespace import DCTERMS, PROV, RDF

from data_atlas.questions import resolutions
from data_atlas.store import Node, Quad, Term, Workspace, default, digest, now
from data_atlas.terms import oa, reason, skill, urn


def kind_of(node: Term) -> str:
    match node:
        case URIRef() if str(node).startswith(str(urn()["statement:"])):
            return "statement"
        case URIRef() if str(node).startswith(str(urn()["version:"])):
            return "version"
        case _:
            return "other"


def values(quads: list[Quad], subject: Term, predicate: URIRef) -> list[Term]:
    return [o for s, p, o, _ in quads if s == subject and p == predicate]


def first(quads: list[Quad], subject: Term, predicate: URIRef) -> Term | None:
    return next((o for s, p, o, _ in quads if s == subject and p == predicate), None)


def sources_of(workspace: Workspace, statement: Node) -> set[Term]:
    return {
        source
        for _, _, resource, _ in workspace.quads(statement, PROV.wasDerivedFrom, None, default())
        if isinstance(resource, URIRef)
        for _, _, source, _ in workspace.quads(resource, oa().hasSource, None, default())
    }


def same_source(workspace: Workspace, version: URIRef) -> set[Term]:
    names = {o for _, _, o, _ in workspace.quads(version, DCTERMS.identifier, None, default())}
    found: set[Term] = {
        s for name in names for s, _, _, _ in workspace.quads(None, DCTERMS.identifier, name, default())
    }
    return {version} | found


def statements_from(workspace: Workspace, versions: set[Term]) -> set[Node]:
    return {
        statement
        for version in versions
        for resource, _, _, _ in workspace.quads(None, oa().hasSource, version, default())
        for statement, _, _, _ in workspace.quads(None, PROV.wasDerivedFrom, resource, default())
        if kind_of(statement) == "statement"
    }


def ended(workspace: Workspace, statement: Node) -> bool:
    return bool(workspace.quads(statement, PROV.wasInvalidatedBy, None, default()))


def end(workspace: Workspace, targets: set[Node], activity: Node, time: Term) -> list[Quad]:
    return [
        quad
        for target in sorted(targets, key=str)
        if not ended(workspace, target)
        for quad in (
            (target, PROV.invalidatedAtTime, time, default()),
            (target, PROV.wasInvalidatedBy, activity, default()),
        )
    ]


def questions(workspace: Workspace, lost: set[Node]) -> list[Quad]:
    made = {
        statement
        for input_ in lost
        for statement, _, _, _ in workspace.quads(None, PROV.wasDerivedFrom, input_, default())
        if (statement, PROV.wasAttributedTo, skill(), default())
        in workspace.quads(statement, PROV.wasAttributedTo, None, default())
        and not ended(workspace, statement)
        and not workspace.quads(None, PROV.wasInvalidatedBy, None, statement)
        and not workspace.quads(None, oa().motivatedBy, oa().questioning, statement)
    }
    found: list[Quad] = []
    for statement in sorted(made, key=str):
        graph = urn()[f"question:{digest(str(statement))}"]
        annotation = urn()[f"node:{digest(str(graph))[:32]}"]
        inputs = {input_ for _, _, input_, _ in workspace.quads(statement, PROV.wasDerivedFrom, None, default())} & lost
        found += [
            (graph, PROV.wasAttributedTo, skill(), default()),
            (skill(), RDF.type, PROV.SoftwareAgent, default()),
            *((graph, PROV.wasDerivedFrom, input_, default()) for input_ in sorted(inputs, key=str)),
            (annotation, RDF.type, oa().Annotation, graph),
            (annotation, oa().motivatedBy, oa().questioning, graph),
            (annotation, oa().hasTarget, statement, graph),
            (annotation, DCTERMS.type, reason("lost-input"), graph),
        ]
    return found


def restore(workspace: Workspace, statement: Node, undo: Node, time: Term) -> list[Quad]:
    copy = urn()[f"statement:{digest(f'{statement} {undo}')}"]
    skip = {PROV.invalidatedAtTime, PROV.wasInvalidatedBy, PROV.wasRevisionOf, PROV.generatedAtTime}
    meta = [
        (copy, p, o, default()) for _, p, o, _ in workspace.quads(statement, None, None, default()) if p not in skip
    ]
    content = [(s, p, o, copy) for s, p, o, _ in workspace.quads(None, None, None, statement)]
    return [
        *meta,
        *content,
        (copy, PROV.wasRevisionOf, statement, default()),
        (copy, PROV.generatedAtTime, time, default()),
    ]


def apply(workspace: Workspace, statement: Node, meta: list[Quad], content: list[Quad]) -> None:
    stamp = first(meta, statement, PROV.generatedAtTime)
    added: list[Quad] = []
    for old in values(meta, statement, PROV.wasRevisionOf):
        match kind_of(old), old:
            case "statement", URIRef():
                activity = urn()[f"activity:{digest(f'{statement} revises {old}')}"]
                added += [
                    (activity, RDF.type, PROV.Activity, default()),
                    (activity, PROV.generated, statement, default()),
                    *end(workspace, {old}, activity, stamp or now()),
                ]
            case _:
                pass
    lost: set[Node] = set()
    for target, _, activity, _ in (quad for quad in content if quad[1] == PROV.wasInvalidatedBy):
        time = first(content, activity, PROV.endedAtTime) or stamp or now()
        match kind_of(target), target, activity:
            case "statement", URIRef(), URIRef():
                targets: set[Node] = {target}
            case "version", URIRef(), URIRef():
                targets = statements_from(workspace, same_source(workspace, target))
            case _:
                continue
        added += end(workspace, targets, activity, time)
        lost |= targets
    undone = {
        (activity, used)
        for activity, p, used, _ in content
        if p == PROV.used and workspace.quads(None, PROV.wasInvalidatedBy, used, default())
    }
    for activity, withdrawal in sorted(undone, key=str):
        time = first(content, activity, PROV.endedAtTime) or stamp or now()
        for target, _, _, _ in workspace.quads(None, PROV.wasInvalidatedBy, withdrawal, default()):
            added += restore(workspace, target, activity, time)
    workspace.add([*added, *resolutions(workspace, content)])
    workspace.add(questions(workspace, lost))
