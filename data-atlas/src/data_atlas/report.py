import re
from datetime import datetime

from pydantic import BaseModel
from rdflib import URIRef
from rdflib.namespace import PROV, RDFS

from data_atlas.answer import Binding, Reader, Source, node, plain, query, text, unique
from data_atlas.changes import kind_of
from data_atlas.forms import words
from data_atlas.links import names, one_line
from data_atlas.questions import is_open
from data_atlas.store import Node, Workspace
from data_atlas.terms import notations, oa, schema


class Undone(BaseModel):
    who: str | None = None
    when: str | None = None
    why: str | None = None


class Finding(BaseModel):
    state: str | None = None
    what: str | None = None
    why: str | None = None
    who: str | None = None
    when: str | None = None
    sources: list[Source] = []
    undone: Undone | None = None


type Line = Finding | dict[str, str | None]


class Report(BaseModel):
    view: str
    rows: list[Line]
    text: str = ""


def tail(term: str | None) -> str | None:
    return term.rsplit("/", 1)[-1] if term else None


def quotes(reader: Reader, statement: Node) -> list[Source]:
    return [Source(source=reader.identifier(version), quote=quote) for version, quote in reader.evidence(statement)]


def pointed(reader: Reader, target: Node) -> list[Source]:
    match kind_of(target):
        case "statement":
            return quotes(reader, target)
        case _:
            return [
                Source(source=reader.identifier(source), quote=str(exact))
                for _, _, source, _ in reader.workspace.quads(target, oa().hasSource, None, None)
                if isinstance(source, URIRef)
                for _, _, selector, _ in reader.workspace.quads(target, oa().hasSelector, None, None)
                if isinstance(selector, URIRef)
                for _, _, exact, _ in reader.workspace.quads(selector, oa().exact, None, None)
            ]


def named(reader: Reader, statement: Node) -> str | None:
    labels = unique(
        label
        for subject, _, _, _ in reader.workspace.quads(None, None, None, statement)
        for _, _, label, _ in reader.workspace.quads(subject, RDFS.label, None, statement)
    )
    return ", ".join(str(label) for label in labels) or None


def failures(reader: Reader, rows: list[Binding]) -> list[Finding]:
    found: list[Finding] = []
    for row in rows:
        graph, used = node(row, "graph"), node(row, "used")
        if graph is not None and kind_of(graph) == "statement" and not reader.current(graph):
            continue
        sources = pointed(reader, used) if used is not None else []
        what = text(row, "identifier") or (reader.name(used) if used is not None else None)
        found.append(
            Finding(
                what=what or next((source.source for source in sources), None),
                why=tail(text(row, "cause")),
                when=text(row, "time"),
                sources=[source for source in sources if source.quote],
            )
        )
    return unique_findings(found)


def unread(reader: Reader, rows: list[Binding]) -> list[Finding]:
    return unique_findings(
        [
            Finding(what=reader.name(cited), sources=quotes(reader, statement))
            for row in rows
            if (statement := node(row, "statement")) is not None
            and (cited := node(row, "cited")) is not None
            and kind_of(cited) != "version"
            and reader.current(statement)
        ]
    )


def untyped(reader: Reader, rows: list[Binding]) -> list[Finding]:
    statements = unique(
        statement for row in rows if (statement := node(row, "statement")) is not None and reader.current(statement)
    )
    return [Finding(what=named(reader, statement), sources=quotes(reader, statement)) for statement in statements]


def missing(reader: Reader, rows: list[Binding]) -> list[Finding]:
    marked = [row for row in rows if "statement" in row and "cited" not in row]
    cited = [row for row in rows if "cited" in row]
    failed = [row for row in rows if "activity" in row]
    lost = unique(made for row in rows if (made := node(row, "made")) is not None and reader.current(made))
    return [
        finding
        for finding in unique_findings(
            [
                *untyped(reader, marked),
                *unread(reader, cited),
                *failures(reader, failed),
                *(Finding(what=about(reader, made), why="lost-input", sources=inputs(reader, made)) for made in lost),
            ]
        )
        if finding.what or finding.sources
    ]


def about(reader: Reader, statement: Node) -> str | None:
    labels = unique(
        label
        for subject, _, _, _ in reader.workspace.quads(None, None, None, statement)
        if (label := reader.label(subject)) is not None
    )
    return ", ".join(labels) or None


def inputs(reader: Reader, statement: Node) -> list[Source]:
    return [source for found in reader.inputs(statement) for source in quotes(reader, found)]


def questions(reader: Reader, rows: list[Binding]) -> list[Finding]:
    annotations = unique(
        annotation
        for row in rows
        if (annotation := node(row, "annotation")) is not None and is_open(reader.workspace, annotation)
    )
    found: list[Finding] = []
    for annotation in annotations:
        mine = [row for row in rows if node(row, "annotation") == annotation]
        subjects = unique(subject for row in mine if (subject := node(row, "subject")) is not None)
        targets = unique(target for row in mine if (target := node(row, "target")) is not None)
        names = unique(name for subject in subjects if (name := reader.name(subject)) is not None)
        names += [] if names else unique(name for target in targets if (name := named(reader, target)) is not None)
        found.append(
            Finding(
                what=", ".join(names) or None,
                why=next((tail(reason) for row in mine if (reason := text(row, "reason"))), None),
                sources=[source for target in targets for source in pointed(reader, target)],
            )
        )
    return found


def source_kinds(reader: Reader, rows: list[Binding]) -> list[Finding]:
    known = notations("source-kind")
    kinds = unique(name for row in rows if (name := text(row, "name")) is not None and name not in known)
    return [
        Finding(what=kind, sources=[Source(source=found) for found in kinded(reader, rows, kind)]) for kind in kinds
    ]


def kinded(reader: Reader, rows: list[Binding], kind: str) -> list[str]:
    return unique(
        found
        for row in rows
        if text(row, "name") == kind
        and (version := node(row, "version")) is not None
        and (found := reader.identifier(version)) is not None
    )


def person(reader: Reader, row: Binding, name: str, statement: Node | None) -> str | None:
    match node(row, name):
        case URIRef() as agent:
            return reader.label(agent)
        case None if statement is not None:
            return next(iter(reader.people(statement)), None)
        case _:
            return None


def withdrawn(reader: Reader, rows: list[Binding]) -> list[Finding]:
    found: list[Finding] = []
    for row in rows:
        target, statement = node(row, "target"), node(row, "statement")
        if target is None or statement is None or kind_of(target) != "version" or not reader.current(statement):
            continue
        undone = (
            Undone(
                who=person(reader, row, "undoer", None),
                when=text(row, "undone"),
                why=text(row, "because"),
            )
            if "undo" in row
            else None
        )
        found.append(
            Finding(
                what=reader.identifier(target),
                who=person(reader, row, "who", statement),
                when=text(row, "when"),
                why=text(row, "why"),
                sources=quotes(reader, statement),
                undone=undone,
            )
        )
    return unique_findings(found)


def sentences(text: str) -> list[str]:
    return [
        found
        for line in text.splitlines()
        for part in re.split(r"(?<=[.!?])\s+", line)
        if re.search(r"[.!?][\"')\]]*$", found := part.strip()) and len(re.findall(r"[^\W\d_]{2,}", found)) >= 3
    ]


def unquoted(reader: Reader, rows: list[Binding]) -> list[Finding]:
    done = str(schema().CompletedActionStatus)
    latest: dict[str, tuple[str, Node]] = {}
    for row in rows:
        match text(row, "identifier"), text(row, "time"), node(row, "version"):
            case str() as name, str() as time, URIRef() as version if text(row, "status") == done:
                if name not in latest or latest[name][0] < time:
                    latest[name] = (time, version)
            case _:
                pass
    found: list[Finding] = []
    for name, (_, version) in sorted(latest.items()):
        held = [
            words(quote)
            for statement in reader.from_source(version)
            if reader.current(statement)
            for _, quote in reader.evidence(statement)
        ]
        found.extend(
            Finding(state="unquoted", what=name, why=sentence)
            for sentence in sentences(reader.text_of(version) or "")
            if not any(words(sentence) in quote or (quote and quote in words(sentence)) for quote in held)
        )
    return found


def read(reader: Reader, rows: list[Binding]) -> list[Finding]:
    done = str(schema().CompletedActionStatus)
    names = sorted(unique(name for row in rows if (name := text(row, "identifier")) is not None))
    kept = [
        name for name in names if any(text(row, "status") == done for row in rows if text(row, "identifier") == name)
    ]
    return [
        *(
            Finding(
                state="read",
                what=name,
                when=max(
                    (
                        time
                        for row in rows
                        if text(row, "identifier") == name
                        and text(row, "status") == done
                        and (time := text(row, "time"))
                    ),
                    default=None,
                ),
                sources=[Source(source=name)],
            )
            for name in kept
        ),
        *(
            Finding(
                state="skipped",
                what=name,
                why=next(
                    (
                        why
                        for row in rows
                        if text(row, "identifier") == name and (why := text(row, "why") or tail(text(row, "cause")))
                    ),
                    None,
                ),
            )
            for name in names
            if name not in kept
        ),
    ]


def links(reader: Reader, rows: list[Binding]) -> list[Finding]:
    ended = {o for _, _, o, _ in reader.workspace.quads(None, PROV.wasInvalidatedBy, None, None)}
    found: list[Finding] = []
    for row in rows:
        statement, out, given, link = node(row, "statement"), node(row, "out"), node(row, "in"), text(row, "link")
        if statement is None or out is None or given is None or kind_of(statement) != "statement":
            continue
        if kind_of(given) != "other" or given in ended or not reader.current(statement):
            continue
        sources = quotes(reader, statement)
        label = reader.label(given)
        shown = reader.qualified(given) or label or str(given)
        unnamed = label is not None and bool(sources) and not names([source.quote or "" for source in sources], label)
        step = reader.label(out) if link_word(link) == "used" else None
        elsewhere = (
            step is not None
            and bool(sources)
            and not names(
                [text_ for version, _ in reader.evidence(statement) if (text_ := reader.text_of(version)) is not None],
                step,
            )
        )
        found.append(
            Finding(
                state="quoted" if sources else "no quote",
                what=f"{reader.qualified(out) or reader.name(out) or out} {link_word(link)} {shown}",
                why=f"quote does not name {shown}"
                if unnamed
                else f"source does not name {step}"
                if elsewhere
                else None,
                sources=sources,
            )
        )
    return sorted(unique_findings(found), key=lambda finding: (finding.state != "no quote", finding.what or ""))


def link_word(link: str | None) -> str:
    return (link or "").rsplit("#", 1)[-1]


def unique_findings(found: list[Finding]) -> list[Finding]:
    return list({finding.model_dump_json(): finding for finding in found}.values())


def columns(reader: Reader, rows: list[Binding]) -> list[Line]:
    return [{name: plain(reader, term) for name, term in row.items()} for row in rows]


def line(row: Line) -> str:
    match row:
        case Finding():
            parts = [row.state, row.what, row.why, row.who, row.when]
            cited = unique(source.source for source in row.sources if source.source)
            back = [row.undone.who, row.undone.when, row.undone.why] if row.undone else []
            undone = " ".join(part for part in back if part)
            return " | ".join(part for part in [*parts, ", ".join(cited), f"↺ {undone}" if undone else ""] if part)
        case dict():
            return " | ".join(value for value in row.values() if value)


def report(workspace: Workspace, view: str, as_of: datetime | None = None) -> Report:
    reader = Reader(workspace, as_of)
    rows = query(workspace, view, folder="reports")
    lines: list[Line]
    match view:
        case "failures":
            lines = [*failures(reader, rows)]
        case "unread":
            lines = [*unread(reader, rows)]
        case "untyped":
            lines = [*untyped(reader, rows)]
        case "missing":
            lines = [*missing(reader, rows)]
        case "questions":
            lines = [*questions(reader, rows)]
        case "source-kinds":
            lines = [*source_kinds(reader, rows)]
        case "withdrawn":
            lines = [*withdrawn(reader, rows)]
        case "read":
            lines = [*read(reader, rows)]
        case "links":
            lines = [*links(reader, rows)]
        case "unquoted":
            lines = [*unquoted(reader, rows)]
        case _:
            lines = columns(reader, rows)
    shown = quoted_line if view == "links" else line
    return Report(view=view, rows=lines, text="\n".join(shown(row) for row in lines))


def quoted_line(row: Line) -> str:
    match row:
        case Finding():
            return " | ".join([line(row), *(f'"{one_line(source.quote)}"' for source in row.sources if source.quote)])
        case dict():
            return line(row)
