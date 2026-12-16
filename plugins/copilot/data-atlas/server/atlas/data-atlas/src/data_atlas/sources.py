import re
from datetime import datetime, time
from pathlib import Path
from typing import Literal as Choice

import pyoxigraph as ox
from pydantic import BaseModel
from rdflib import Literal, URIRef
from rdflib.namespace import DCTERMS, PROV, RDF, RDFS, SKOS, XSD

from data_atlas.store import Quad, Workspace, default, digest, fresh, now
from data_atlas.terms import cause, kind, schema, skill, urn

type Extra = tuple[URIRef | None, URIRef, URIRef | Literal]
type State = Choice["new", "unchanged", "changed", "moved", "missing", "unreadable"]


class Added(BaseModel):
    source: str
    identifier: str
    state: State
    text: str | None
    revises: str | None = None
    pieces: dict[int, str] | None = None


class Piece(BaseModel):
    text: str
    speaker: str | None = None
    at: time | None = None
    when: datetime | None = None


NAME = r"([^:\]>\[]{1,80}?)"
STAMPED = rf"^\[(\d{{4}}-\d{{2}}-\d{{2}}T[^\]]+)\]\s*{NAME}:\s*\S"
OFFSET = rf"^\[(\d{{1,2}}):(\d{{2}}):(\d{{2}})\]\s*{NAME}:\s*\S"
CUE = r"^(\d{1,2}):(\d{2}):(\d{2})\.\d+\s*-->[^<]*<v\s+([^>]+)>"
BARE = r"^([A-Z][\w'.-]*(?:\s+[A-Z][\w'.-]*){1,3}):\s+\S"
ITEM = r"^(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||\[)"


def turn(text: str) -> Piece:
    match re.match(STAMPED, text), re.match(OFFSET, text) or re.match(CUE, text), re.match(BARE, text):
        case re.Match() as found, _, _:
            stamp, who = found.groups()
            return Piece(text=text, speaker=who.strip(), when=datetime.fromisoformat(stamp))
        case None, re.Match() as found, _:
            hours, minutes, seconds, who = found.groups()
            return Piece(text=text, speaker=who.strip(), at=time(int(hours), int(minutes), int(seconds)))
        case None, None, re.Match() as found:
            return Piece(text=text, speaker=found.group(1))
        case _:
            return Piece(text=text)


def opens(line: str) -> bool:
    return bool(re.match(ITEM, line)) or turn(line).speaker is not None


def cut(text: str, kind_name: str | None) -> list[Piece]:
    lines = text.split("\n")
    match kind_name:
        case "code":
            return [Piece(text=line.strip()) for line in lines if line.strip()]
        case _:
            blocks: list[list[str]] = []
            for line in lines:
                match line.strip(), blocks:
                    case "", _:
                        blocks.append([])
                    case found, [*_, [head, *_] as open_block] if not opens(found) and not head.lstrip().startswith(
                        "#"
                    ):
                        open_block.append(line)
                    case _:
                        blocks.append([line])
            return [turn("\n".join(block).strip()) for block in blocks if block]


def numbered(found: list[Piece]) -> dict[int, str]:
    return {index: piece.text for index, piece in enumerate(found, start=1)}


def kind_of(workspace: Workspace, version: URIRef) -> str | None:
    return next(
        (
            str(o).rsplit("/", 1)[-1]
            for _, _, o, _ in workspace.quads(version, DCTERMS.type, None, None)
            if "/source-kind/" in str(o)
        ),
        None,
    )


def pieces_of(workspace: Workspace, version: URIRef) -> list[Piece]:
    return cut(workspace.snapshot(snapshot_key(str(version))) or "", kind_of(workspace, version))


def version_iri(key: str) -> URIRef:
    return urn()[f"version:{key}"]


def person_iri(label: str) -> URIRef:
    return urn()[f"person:{digest(label.strip().casefold())[:32]}"]


def latest(workspace: Workspace, identifier: str) -> URIRef | None:
    term = str(ox.Literal(identifier))
    rows = workspace.store.query(
        """
        PREFIX prov: <http://www.w3.org/ns/prov#>
        PREFIX dct: <http://purl.org/dc/terms/>
        SELECT ?v ?t WHERE {
            ?v dct:identifier TERM .
            GRAPH ?g { ?a prov:used ?v ; prov:endedAtTime ?t ; dct:identifier TERM }
        } ORDER BY DESC(?t) LIMIT 1
        """.replace("TERM", term)
    )
    match rows:
        case ox.QuerySolutions():
            return next((URIRef(str(found.value)) for row in rows if isinstance(found := row["v"], ox.NamedNode)), None)
        case _:
            return None


def seen_at(workspace: Workspace, version: URIRef) -> set[str]:
    return {str(o) for _, _, o, _ in workspace.quads(version, DCTERMS.identifier, None, default())}


def record(workspace: Workspace, version: URIRef, identifier: str, status: URIRef, extra: list[Extra]) -> None:
    graph = fresh("read")
    activity = fresh("activity")
    content: list[tuple[URIRef, URIRef, URIRef | Literal]] = [
        (activity, RDF.type, PROV.Activity),
        (activity, PROV.used, version),
        (activity, DCTERMS.identifier, Literal(identifier)),
        (activity, PROV.endedAtTime, now()),
        (activity, PROV.wasAssociatedWith, skill()),
        (activity, schema().actionStatus, status),
        *((activity if s is None else s, p, o) for s, p, o in extra),
    ]
    quads: list[Quad] = [
        (version, DCTERMS.identifier, Literal(identifier), default()),
        (graph, PROV.wasAttributedTo, skill(), default()),
        (skill(), RDF.type, PROV.SoftwareAgent, default()),
        (graph, PROV.wasDerivedFrom, version, default()),
        *((s, p, o, graph) for s, p, o in content),
    ]
    workspace.add(quads)


def state_of(workspace: Workspace, version: URIRef, identifier: str) -> tuple[State, URIRef | None]:
    previous = latest(workspace, identifier)
    match previous:
        case found if found == version:
            return "unchanged", None
        case URIRef() as found:
            return "changed", found
        case None if seen_at(workspace, version):
            return "moved", None
        case None:
            return "new", None


def kind_triples(version: URIRef, name: str) -> list[Extra]:
    return [(version, DCTERMS.type, kind(name)), (kind(name), SKOS.notation, Literal(name))]


def refuse_pattern(path: Path) -> None:
    if not path.is_file() and any(char in str(path) for char in "*?["):
        raise ValueError(f"{path} is a pattern, not a file. Read each file by its own path.")


def add_source(
    workspace: Workspace, path: Path, kind_name: str, identifier: str | None = None, when: datetime | None = None
) -> Added:
    name = identifier or str(path)
    refuse_pattern(path)
    if not path.is_file():
        previous = latest(workspace, name) or urn()[f"path:{digest(name)}"]
        record(workspace, previous, name, schema().FailedActionStatus, [(None, DCTERMS.type, cause("not-found"))])
        return Added(source=str(previous), identifier=name, state="missing", text=None)
    data = path.read_bytes()
    key = digest(data)
    version = version_iri(key)
    workspace.keep(key, data)
    state, previous = state_of(workspace, version, name)
    revision: list[Extra] = [(version, PROV.wasRevisionOf, previous)] if previous is not None else []
    if when is not None:
        stamp = when.isoformat().replace("+00:00", "Z")
        revision.append((version, PROV.generatedAtTime, Literal(stamp, datatype=XSD.dateTime)))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        record(
            workspace,
            version,
            name,
            schema().FailedActionStatus,
            [(None, DCTERMS.type, cause("unreadable")), *kind_triples(version, kind_name), *revision],
        )
        return Added(source=str(version), identifier=name, state="unreadable", text=None)
    record(workspace, version, name, schema().CompletedActionStatus, [*kind_triples(version, kind_name), *revision])
    return Added(
        source=str(version),
        identifier=name,
        state=state,
        text=None,
        revises=str(previous) if previous else None,
        pieces=numbered(cut(text, kind_name)),
    )


def add_words(
    workspace: Workspace, words: str, who: str, when: datetime, name: str | None = None, kind_name: str = "user"
) -> Added:
    stamp = when.isoformat().replace("+00:00", "Z")
    key = digest(f"{who}\n{stamp}\n{words}")
    version = version_iri(key)
    identifier = name or f"words/{who}/{stamp}"
    workspace.keep(key, words.encode())
    state, _ = state_of(workspace, version, identifier)
    person = person_iri(who)
    record(
        workspace,
        version,
        identifier,
        schema().CompletedActionStatus,
        [
            *kind_triples(version, kind_name),
            (version, PROV.wasAttributedTo, person),
            (version, PROV.generatedAtTime, Literal(stamp, datatype=XSD.dateTime)),
            (person, RDF.type, PROV.Person),
            (person, RDFS.label, Literal(who)),
        ],
    )
    return Added(
        source=str(version), identifier=identifier, state=state, text=None, pieces=numbered(cut(words, kind_name))
    )


def offer_sources(workspace: Workspace, identifiers: list[str], reason: str | None = None) -> list[str]:
    for name in identifiers:
        record(
            workspace,
            latest(workspace, name) or urn()[f"path:{digest(name)}"],
            name,
            schema().PotentialActionStatus,
            [(None, DCTERMS.description, Literal(reason))] if reason else [],
        )
    return identifiers


def snapshot_key(version: str) -> str:
    return version.removeprefix(str(urn()["version:"]))
