import json
from collections.abc import Iterable, Mapping
from typing import Literal as Choice

from pydantic import BaseModel, JsonValue
from rdflib import BNode, Dataset, Literal, URIRef
from rdflib.namespace import DCTERMS, PROV, RDF, RDFS

from data_atlas import export, model, shape
from data_atlas.asking import Asked, described
from data_atlas.changes import apply
from data_atlas.links import link_quads
from data_atlas.questions import grouped, surface
from data_atlas.sources import person_iri, snapshot_key, version_iri
from data_atlas.store import Node, Quad, Term, Workspace, default, digest, fresh, now
from data_atlas.terms import adopted, cause, cause_reasons, kind_labels, oa, schema, skill, urn


class Change(BaseModel):
    kind: Choice["ending", "dispute", "revision", "undo", "reply", "question"]
    who: list[str] = []
    when: list[str] = []
    why: list[str] = []
    targets: list[str] = []
    text: str = ""


class Outcome(BaseModel):
    label: str
    id: str | None
    outcome: Choice["stored", "unchanged", "refused", "checked"]
    causes: list[str] = []
    reasons: list[str] = []
    changes: list[Change] = []


class Written(BaseModel):
    graphs: list[Outcome]
    labels: dict[str, str]
    questions: list[Asked] = []


def relabel(value: JsonValue, labels: dict[str, str]) -> JsonValue:
    match value:
        case str() if value in labels:
            return labels[value]
        case list():
            return [relabel(item, labels) for item in value]
        case dict():
            return {key: relabel(item, labels) for key, item in value.items()}
        case _:
            return value


def parse(graphs: list[model.NamedGraph], labels: dict[str, str]) -> list[Quad]:
    raw: JsonValue = [graph.model_dump(mode="json", by_alias=True, exclude_none=True) for graph in graphs]
    document = {"@context": export.context()["@context"], "@graph": relabel(raw, labels)}
    dataset = Dataset().parse(data=json.dumps(document), format="json-ld")
    found: list[Quad] = []
    for s, p, o, g in dataset.quads():
        match s, p, o, g:
            case URIRef() | BNode(), URIRef(), URIRef() | BNode() | Literal(), URIRef() | BNode():
                found.append((s, p, o, g))
            case URIRef() | BNode(), URIRef(), URIRef() | BNode() | Literal(), _:
                found.append((s, p, o, default()))
            case _:
                pass
    return found


def node_for(label: str) -> Node:
    return BNode(label.removeprefix("_:")) if label.startswith("_:") else URIRef(label)


def label_of(node: Node) -> str:
    match node:
        case BNode():
            return f"_:{node}"
        case URIRef():
            return str(node)


def resolved(quads: list[Quad]) -> dict[Node, URIRef]:
    typed = {(s, o) for s, p, o, _ in quads if p == RDF.type and isinstance(s, BNode)}
    names = {s: str(o) for s, p, o, _ in quads if p == RDFS.label and isinstance(s, BNode)}
    people = {s: person_iri(names[s]) for s, kind in typed if kind == PROV.Person and s in names}
    agents = {s: skill() for s, kind in typed if kind == PROV.SoftwareAgent}
    return {**people, **agents}


def substitute(quads: list[Quad], mapping: Mapping[Node, Node]) -> list[Quad]:
    def term[T: Term](node: T) -> T | Node:
        match node:
            case URIRef() | BNode():
                return mapping.get(node, node)
            case _:
                return node

    return [(term(s), p, term(o), term(g)) for s, p, o, g in quads]


def reach(quads: list[Quad], start: Node, stop: set[Node], follow: set[URIRef]) -> list[Quad]:
    pool = [quad for quad in quads if quad[3] == default()]
    seen = {start}
    frontier = [start]
    found: list[Quad] = []
    while frontier:
        subject = frontier.pop()
        for quad in (quad for quad in pool if quad[0] == subject):
            found.append(quad)
            match quad[2]:
                case BNode() as nxt if nxt not in seen and nxt not in stop:
                    seen.add(nxt)
                    frontier.append(nxt)
                case URIRef() as nxt if nxt not in seen and nxt not in stop and nxt in follow:
                    seen.add(nxt)
                    frontier.append(nxt)
                case _:
                    pass
    return found


def values(quads: Iterable[Quad], subject: Term, predicate: URIRef) -> list[Term]:
    return [o for s, p, o, _ in quads if s == subject and p == predicate]


def evidence(meta: list[Quad], graph: Node) -> list[tuple[URIRef, str]]:
    return [
        (source, str(exact))
        for resource in values(meta, graph, PROV.wasDerivedFrom)
        for source in values(meta, resource, oa().hasSource)
        if isinstance(source, URIRef)
        for selector in values(meta, resource, oa().hasSelector)
        for exact in values(meta, selector, oa().exact)
    ]


def quote_found(workspace: Workspace, source: URIRef, exact: str) -> bool:
    match str(source).startswith(str(version_iri(""))), workspace.snapshot(snapshot_key(str(source))):
        case True, str() as text:
            return exact in text
        case _:
            return False


def change_causes(meta: list[Quad], content: list[Quad], graph: Node) -> set[str]:
    both = [*meta, *content]
    people = [o for o in values(meta, graph, PROV.wasAttributedTo) if o != skill()]
    stamped = values(meta, graph, PROV.generatedAtTime)
    endings = {o for _, p, o, _ in content if p == PROV.wasInvalidatedBy and isinstance(o, URIRef | BNode)}
    disputes = {s for s, p, o, _ in content if p == oa().motivatedBy and o == oa().assessing}
    found: set[str] = set()
    for activity in endings:
        found |= {"no-person"} if not (values(both, activity, PROV.wasAssociatedWith) or people) else set()
        found |= {"no-reason"} if not values(both, activity, DCTERMS.description) else set()
        found |= {"no-time"} if not (values(both, activity, PROV.endedAtTime) or stamped) else set()
    for annotation in disputes:
        found |= {"no-person"} if not (values(both, annotation, DCTERMS.creator) or people) else set()
        reasons = [*values(both, annotation, oa().bodyValue), *values(both, annotation, DCTERMS.description)]
        found |= {"no-reason"} if not reasons else set()
        found |= {"no-time"} if not (values(both, annotation, DCTERMS.created) or stamped) else set()
    return found


def named(quads: list[Quad], nodes: list[Term]) -> list[str]:
    labels: dict[Term, str] = {s: str(o) for s, p, o, _ in quads if p == RDFS.label}
    return sorted({labels.get(node, str(node)) for node in nodes})


def texts(nodes: list[Term]) -> list[str]:
    return sorted({str(node) for node in nodes})


def target_names(workspace: Workspace, quads: list[Quad], target: str) -> list[str]:
    node: Node = URIRef(target) if ":" in target else BNode(target)
    labels = sorted({str(o) for s, p, o, _ in quads if s == node and p == RDFS.label})
    identifiers = sorted({str(o) for _, _, o, _ in workspace.quads(node, DCTERMS.identifier, None, None)})
    inner = sorted(
        {
            str(label)
            for subject, _, _, _ in workspace.quads(None, None, None, node)
            if not str(subject).startswith(str(urn()["person:"]))
            for _, _, label, _ in workspace.quads(subject, RDFS.label, None, None)
        }
    )
    match identifiers, labels:
        case [first, *_], _:
            return [first]
        case [], [_, *_]:
            return labels
        case _:
            return inner


def spoken(workspace: Workspace, quads: list[Quad], change: Change) -> Change:
    what = sorted({name for target in change.targets for name in target_names(workspace, quads, target)})
    head = ", ".join(change.who) + (f" ({', '.join(change.when)})" if change.when else "")
    parts = [part for part in ["; ".join(change.why), ", ".join(what)] if part]
    kind = kind_labels().get(change.kind, change.kind)
    return change.model_copy(update={"text": ": ".join([part for part in [kind, head, " → ".join(parts)] if part])})


def describe(workspace: Workspace, meta: list[Quad], content: list[Quad], graph: Node) -> list[Change]:
    both = [*meta, *content]
    people = [o for o in values(meta, graph, PROV.wasAttributedTo) if o != skill()]
    stamped = values(meta, graph, PROV.generatedAtTime)
    motivated = {(s, o) for s, p, o, _ in content if p == oa().motivatedBy}
    endings = [(s, o) for s, p, o, _ in content if p == PROV.wasInvalidatedBy]
    activities = {s for s, p, o, _ in content if p == RDF.type and o == PROV.Activity}
    ending_acts = {activity for _, activity in endings}
    undos = [(s, o) for s, p, o, _ in content if p == PROV.used and s in activities and s not in ending_acts]
    found = [
        Change(
            kind="ending",
            who=named(both, [*values(both, activity, PROV.wasAssociatedWith), *people]),
            when=texts([*values(both, activity, PROV.endedAtTime), *stamped]),
            why=texts(values(both, activity, DCTERMS.description)),
            targets=[str(target)],
        )
        for target, activity in endings
    ]
    found += [
        Change(
            kind="undo",
            who=named(both, [*values(both, activity, PROV.wasAssociatedWith), *people]),
            when=texts([*values(both, activity, PROV.endedAtTime), *stamped]),
            why=texts(values(both, activity, DCTERMS.description)),
            targets=[str(used)],
        )
        for activity, used in undos
    ]
    kinds: dict[Term, Choice["dispute", "reply", "question"]] = {
        oa().assessing: "dispute",
        oa().replying: "reply",
        oa().questioning: "question",
    }
    found += [
        Change(
            kind=kinds[motive],
            who=named(both, [*values(both, annotation, DCTERMS.creator), *people]),
            when=texts([*values(both, annotation, DCTERMS.created), *stamped]),
            why=texts([*values(both, annotation, oa().bodyValue), *values(both, annotation, DCTERMS.description)]),
            targets=texts(values(both, annotation, oa().hasTarget)),
        )
        for annotation, motive in sorted(motivated, key=str)
        if motive in kinds
    ]
    found += [
        Change(kind="revision", who=named(both, people), when=texts(stamped), targets=[str(old)])
        for old in values(meta, graph, PROV.wasRevisionOf)
    ]
    return [spoken(workspace, both, change) for change in found]


def check(workspace: Workspace, meta: list[Quad], content: list[Quad], graph: Node) -> set[str]:
    quoted = evidence(meta, graph)
    made = (graph, PROV.wasAttributedTo, skill()) in {(s, p, o) for s, p, o, _ in meta}
    inputs = values(meta, graph, PROV.wasDerivedFrom)
    ended = {o for _, _, o, _ in workspace.quads(None, PROV.wasInvalidatedBy, None, None)} | {
        o for _, p, o, _ in content if p == PROV.wasInvalidatedBy
    }
    linked = bool(link_quads(content, ended))
    found: set[str] = set()
    match quoted, made and bool(inputs) and not linked:
        case [], False:
            found.add("no-quote")
        case [], True:
            pass
        case _:
            found |= (
                {"quote-not-in-source"}
                if not all(quote_found(workspace, source, exact) for source, exact in quoted)
                else set()
            )
    terms = [str(p) for _, p, _, _ in [*meta, *content]] + [str(o) for _, p, o, _ in [*meta, *content] if p == RDF.type]
    found |= {"not-valid"} if not all(adopted(term) for term in terms) else set()
    numbers = [o for s, _, o, _ in meta if s == graph and isinstance(o, Literal) and isinstance(o.value, int | float)]
    found |= {"not-valid"} if numbers else set()
    return found | change_causes(meta, content, graph)


def show(term: Term, colors: dict[BNode, str]) -> str:
    match term:
        case BNode() if term in colors:
            return colors[term]
        case _:
            return term.n3()


def refine(rows: list[tuple[Node, URIRef, Term, str]], colors: dict[BNode, str]) -> dict[BNode, str]:
    blanks = sorted(colors, key=str)
    while True:
        refined = {
            blank: digest(
                colors[blank]
                + repr(
                    sorted(
                        [("out", str(p), show(o, colors), f) for s, p, o, f in rows if s == blank]
                        + [("in", str(p), show(s, colors), f) for s, p, o, f in rows if o == blank]
                    )
                )
            )
            for blank in blanks
        }
        match len(set(refined.values())) == len(set(colors.values())):
            case True:
                return refined
            case False:
                colors = refined


def context_colors(quads: list[Quad], parts: dict[Node, list[Quad]]) -> dict[BNode, str]:
    owners: dict[BNode, set[Node]] = {}
    for name, part in parts.items():
        for term in {term for s, _, o, _ in part for term in (s, o) if isinstance(term, BNode) and term != name}:
            owners.setdefault(term, set()).add(name)
    shared = {blank for blank, found in owners.items() if len(found) > 1}
    rows = [(s, p, o, "") for s, p, o, _ in quads]
    blanks = {term for s, _, o, _ in rows for term in (s, o) if isinstance(term, BNode)}
    colors = refine(rows, dict.fromkeys(blanks, "b"))
    return {blank: color for blank, color in colors.items() if blank in shared}


def canonical(
    meta: list[Quad], content: list[Quad], graph: Node, taken: set[str], shared: dict[BNode, str]
) -> tuple[str, dict[Node, URIRef]]:
    this = urn()["this"]
    rows = [
        (this if s == graph else s, p, this if o == graph else o, flag)
        for flag, quads in (("m", meta), ("c", content))
        for s, p, o, _ in quads
    ]
    blanks = sorted({term for s, _, o, _ in rows for term in (s, o) if isinstance(term, BNode)}, key=str)
    colors = refine(rows, {blank: shared.get(blank, "b") for blank in blanks})
    first = digest("\n".join(sorted(f"{show(s, colors)} {p.n3()} {show(o, colors)} {f}" for s, p, o, f in rows)))
    key = next(
        candidate
        for index in range(len(taken) + 1)
        if (candidate := first if index == 0 else digest(f"{first}:{index}")) not in taken
    )
    taken.add(key)
    groups: dict[str, list[BNode]] = {}
    for blank in blanks:
        groups.setdefault(colors[blank], []).append(blank)
    mapping: dict[Node, URIRef] = {
        blank: urn()[f"node:{key[:32]}:{color[:16]}" + (f":{index}" if len(members) > 1 else "")]
        for color, members in groups.items()
        for index, blank in enumerate(members)
    }
    return key, {**mapping, graph: urn()[f"statement:{key}"]}


def order(names: list[Node], parts: dict[Node, list[Quad]]) -> list[Node]:
    needs = {
        name: {other for other in names if other != name and any(other in (s, o) for s, _, o, _ in parts[name])}
        for name in names
    }
    done: list[Node] = []
    while len(done) < len(names):
        ready = [name for name in names if name not in done and needs[name] <= set(done)]
        done.append(ready[0] if ready else next(name for name in names if name not in done))
    return done


def refusal(workspace: Workspace, causes: set[str], quoted: list[tuple[URIRef, str]]) -> None:
    graph = fresh("refusal")
    activity = fresh("activity")
    origin = quoted[0][0] if quoted else fresh("input")
    content: list[tuple[Node, URIRef, Term]] = [
        (activity, RDF.type, PROV.Activity),
        (activity, schema().actionStatus, schema().FailedActionStatus),
        (activity, PROV.wasAssociatedWith, skill()),
        (activity, PROV.endedAtTime, now()),
        *((activity, DCTERMS.type, cause(name)) for name in sorted(causes)),
    ]
    for source, exact in quoted:
        resource, selector = fresh("node"), fresh("node")
        content += [
            (activity, PROV.used, resource),
            (resource, RDF.type, oa().SpecificResource),
            (resource, oa().hasSource, source),
            (resource, oa().hasSelector, selector),
            (selector, RDF.type, oa().TextQuoteSelector),
            (selector, oa().exact, Literal(exact)),
        ]
    workspace.add(
        [
            (graph, PROV.wasAttributedTo, skill(), default()),
            (skill(), RDF.type, PROV.SoftwareAgent, default()),
            (graph, PROV.wasDerivedFrom, origin, default()),
            *((s, p, o, graph) for s, p, o in content),
        ]
    )


def restored(quads: list[Quad], names: list[Node]) -> dict[Node, BNode]:
    statement, node = str(urn()["statement:"]), str(urn()["node:"])
    given = {str(name): name for name in names if str(name).startswith(statement)}
    keys = {name.removeprefix(statement)[:32] for name in given}
    return {
        term: BNode(f"atlasre{digest(str(term))[:24]}")
        for s, _, o, g in quads
        for term in (s, o, g)
        if isinstance(term, URIRef)
        and (str(term) in given or (str(term).startswith(node) and str(term).removeprefix(node).split(":")[0] in keys))
    } | {name: BNode(f"atlasre{digest(str(name))[:24]}") for name in given.values()}


def rows_of(meta: list[Quad], content: list[Quad], graph: Node) -> list[tuple[Node, URIRef, Term, str]]:
    this = urn()["this"]
    return [
        (this if s == graph else s, p, this if o == graph else o, flag)
        for flag, quads in (("m", meta), ("c", content))
        for s, p, o, _ in quads
    ]


def shape_of(meta: list[Quad], content: list[Quad], graph: Node) -> tuple[dict[BNode, str], list[str]] | None:
    rows = rows_of(meta, content, graph)
    blanks = {term for s, _, o, _ in rows for term in (s, o) if isinstance(term, BNode)}
    colors = refine(rows, dict.fromkeys(blanks, "b"))
    if len(set(colors.values())) < len(colors):
        return None
    return colors, sorted(f"{show(s, colors)} {p.n3()} {show(o, colors)} {f}" for s, p, o, f in rows)


def minted_node(term: Term, statement: URIRef) -> bool:
    prefix = str(urn()["node:"])
    key = str(statement).removeprefix(str(urn()["statement:"]))[:32]
    return str(term).startswith(prefix) and str(term).removeprefix(prefix).split(":")[0] == key


def stored_parts(
    workspace: Workspace, statement: URIRef, predicates: set[URIRef]
) -> tuple[list[Quad], list[Quad], dict[BNode, URIRef]]:
    seen: set[Term] = {statement}
    frontier: list[Node] = [statement]
    meta: list[Quad] = []
    while frontier:
        current = frontier.pop()
        for quad in workspace.quads(current, None, None, default()):
            if current == statement and quad[1] not in predicates:
                continue
            meta.append(quad)
            match quad[2]:
                case URIRef() as nxt if minted_node(nxt, statement) and nxt not in seen:
                    seen.add(nxt)
                    frontier.append(nxt)
                case _:
                    pass
    content = workspace.quads(None, None, None, statement)
    nodes = {
        term
        for s, _, o, _ in [*meta, *content]
        for term in (s, o)
        if isinstance(term, URIRef) and minted_node(term, statement)
    }
    blanks = {BNode(f"atlasold{digest(str(node))[:24]}"): node for node in nodes}
    back: dict[Node, Node] = {node: blank for blank, node in blanks.items()}
    return substitute(meta, back), substitute(content, back), blanks


def candidates(workspace: Workspace, meta: list[Quad], target: Node) -> list[URIRef]:
    quoted = [
        statement
        for _, p, exact, _ in meta
        if p == oa().exact
        for selector, _, _, _ in workspace.quads(None, oa().exact, exact, default())
        for resource, _, _, _ in workspace.quads(None, oa().hasSelector, selector, default())
        for statement, _, _, _ in workspace.quads(None, PROV.wasDerivedFrom, resource, default())
    ]
    derived = [
        statement
        for s, p, given, _ in meta
        if s == target and p == PROV.wasDerivedFrom and isinstance(given, URIRef)
        for statement, _, _, _ in workspace.quads(None, PROV.wasDerivedFrom, given, default())
    ]
    return sorted(
        {
            found
            for found in [*quoted, *derived]
            if isinstance(found, URIRef) and str(found).startswith(str(urn()["statement:"]))
        },
        key=str,
    )


def matched(
    workspace: Workspace, meta: list[Quad], content: list[Quad], target: Node, used: set[URIRef]
) -> tuple[URIRef, dict[Node, URIRef]] | None:
    meta = [quad for quad in meta if quad[0] == target or isinstance(quad[0], BNode)]
    mine = shape_of(meta, content, target)
    if mine is None:
        return None
    colors, shape = mine
    predicates = {p for s, p, _, _ in meta if s == target}
    for statement in candidates(workspace, meta, target):
        if statement in used:
            continue
        old_meta, old_content, nodes = stored_parts(workspace, statement, predicates)
        theirs = shape_of(old_meta, old_content, statement)
        if theirs is None or theirs[1] != shape:
            continue
        by_color = {color: blank for blank, color in theirs[0].items()}
        return statement, {blank: nodes[by_color[color]] for blank, color in colors.items()}
    return None


def write(
    workspace: Workspace, graphs: list[model.NamedGraph], *, dry_run: bool = False, labels: dict[str, str] | None = None
) -> Written:
    quads = parse(graphs, labels or {})
    people = resolved(quads)
    quads = substitute(quads, people)
    given = [node_for(str(relabel(graph.node_id, labels or {}))) for graph in graphs]
    back = restored(quads, given)
    quads = substitute(quads, back)
    names = sorted((back.get(name, name) for name in given), key=lambda name: name not in back.values())
    shown: dict[Node, Node] = {synthetic: original for original, synthetic in back.items()}
    unfit = {
        node_for(str(relabel(graph.node_id, labels or {}))): found
        for graph in graphs
        if (found := shape.problems(graph))
    }
    stop = set(names)
    follow = {
        node
        for s, _, o, _ in quads
        for node in (s, o)
        if isinstance(node, URIRef) and (node == skill() or str(node).startswith(str(urn()["person:"])))
    }
    parts = {
        name: [*reach(quads, name, stop - {name}, follow), *(quad for quad in quads if quad[3] == name)]
        for name in names
    }
    shared = context_colors(quads, parts)
    mapping: dict[Node, URIRef] = {}
    refused: set[Node] = set()
    taken: set[str] = set()
    used: set[URIRef] = set()
    outcomes: list[Outcome] = []
    for name in order(names, parts):
        current = substitute(quads, mapping)
        target = mapping.get(name, name)
        meta = reach(current, target, {mapping.get(other, other) for other in stop} - {target}, follow)
        content = [quad for quad in current if quad[3] == target]
        _, trial = canonical(meta, content, target, set(taken), shared)
        known = workspace.has_statement(trial[target])
        same = None if known else matched(workspace, meta, content, target, used)
        if same is not None:
            statement, nodes = same
            used.add(statement)
            mapping |= {node: iri for node, iri in nodes.items() if node not in mapping}
            mapping[name] = statement
            outcomes.append(
                Outcome(
                    label=label_of(shown.get(name, name)),
                    id=str(statement),
                    outcome="checked" if dry_run else "unchanged",
                    changes=describe(workspace, meta, content, target) if dry_run else [],
                )
            )
            continue
        regroup = grouped(workspace, content) if not dry_run and not known else {}
        if regroup:
            mapping |= regroup
            current = substitute(quads, mapping)
            meta = reach(current, target, {mapping.get(other, other) for other in stop} - {target}, follow)
            content = [quad for quad in current if quad[3] == target]
        causes = check(workspace, meta, content, target)
        causes |= {"off-form"} if shown.get(name, name) in unfit else set()
        causes |= (
            {"not-valid"} if any(other in (s, o) for s, _, o, _ in [*meta, *content] for other in refused) else set()
        )
        if causes:
            refused.add(name)
            if not dry_run:
                refusal(workspace, causes, evidence(meta, target))
            outcomes.append(
                Outcome(
                    label=label_of(shown.get(name, name)),
                    id=None,
                    outcome="refused",
                    causes=sorted(causes),
                    reasons=[f"{code}: {why}" for code, why in sorted(cause_reasons().items()) if code in causes]
                    + unfit.get(shown.get(name, name), []),
                )
            )
            continue
        _, minted = canonical(meta, content, target, taken, shared)
        mapping |= {node: iri for node, iri in minted.items() if node not in mapping}
        statement = minted[target]
        mapping[name] = statement
        stored = substitute([*meta, *content], minted)
        match dry_run, workspace.has_statement(statement):
            case True, _:
                outcomes.append(
                    Outcome(
                        label=label_of(shown.get(name, name)),
                        id=str(statement),
                        outcome="checked",
                        changes=describe(workspace, meta, content, target),
                    )
                )
            case False, True:
                outcomes.append(Outcome(label=label_of(shown.get(name, name)), id=str(statement), outcome="unchanged"))
            case False, False:
                workspace.add(stored)
                apply(
                    workspace,
                    statement,
                    [quad for quad in stored if quad[3] == default()],
                    [quad for quad in stored if quad[3] == statement],
                )
                outcomes.append(
                    Outcome(
                        label=label_of(shown.get(name, name)),
                        id=str(statement),
                        outcome="stored",
                        changes=describe(workspace, meta, content, target),
                    )
                )
    return Written(
        questions=[] if dry_run else described(workspace, surface(workspace)),
        graphs=outcomes,
        labels={
            label_of(node): str(iri)
            for node, iri in {**people, **mapping}.items()
            if isinstance(node, BNode) and not str(node).startswith("atlasre")
        },
    )
