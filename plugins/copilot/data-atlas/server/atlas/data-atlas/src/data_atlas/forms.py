import json
import re
from datetime import datetime, time, timedelta
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, JsonValue, StringConstraints, model_validator
from rdflib import Literal as Text
from rdflib import URIRef
from rdflib.namespace import PROV, RDFS, SKOS

from data_atlas import model
from data_atlas.sources import Piece, latest, pieces_of
from data_atlas.store import Workspace, digest
from data_atlas.write import Outcome, Written, write


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def words(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def missing_words(quote: str, named: dict[str, list[str]]) -> list[str]:
    held = words(quote)
    return [f"{field} {value!r}" for field, values in named.items() for value in values if words(value) not in held]


type PieceId = Annotated[str, StringConstraints(pattern=r"^.+#[1-9][0-9]*$")]


class Ground(Form):
    cites: list[str] = []
    primary: str | None = None
    revises: str | None = None
    unsure: bool = False


class Evidence(Ground):
    piece: PieceId | None = None
    based_on: list[str] = []

    @model_validator(mode="after")
    def _one_ground(self) -> Self:
        match self.piece, self.based_on:
            case str(), []:
                return self
            case None, [_, *_]:
                return self
            case _:
                raise ValueError("give piece, or based_on statement ids, not both")


class Meaning(Ground):
    piece: PieceId
    term: str
    aliases: list[str] = []
    code: str | None = None
    code_list: str | None = None


class Thing(Evidence):
    name: str
    kind: Literal["catalog", "dataset", "service", "table", "field"]
    part_of: str | None = None
    identifier: str | None = None
    owner: str | None = None
    rules: list[str] = []

    @model_validator(mode="after")
    def _field_in_table(self) -> Self:
        match self.kind, self.part_of:
            case "field", None:
                raise ValueError("a field needs part_of, the table that holds it")
            case _:
                return self


class Link(Evidence):
    kind: Literal["derived", "same", "close", "about", "read_by", "made_by"]
    to: str | None = None
    sources: list[str] = []
    step: str | None = None
    code: bool = False

    @model_validator(mode="after")
    def _fits_kind(self) -> Self:
        match self.kind, self.to:
            case "read_by", str():
                raise ValueError("a read_by link names the step and its sources, not to")
            case "read_by", None:
                pass
            case _, None:
                raise ValueError("this link kind needs to")
            case _:
                pass
        match self.kind, self.step, self.code, self.sources:
            case "read_by", str(), _, [_, *_]:
                return self
            case "made_by", str(), _, []:
                return self
            case "read_by" | "made_by", _, _, _:
                raise ValueError("read_by needs step and sources; made_by needs step and no sources")
            case _, _, _, []:
                raise ValueError("this link kind needs sources")
            case "derived", _, _, _:
                return self
            case _, None, False, _:
                return self
            case _:
                raise ValueError("step and code belong only on derived, read_by and made_by links")


class Comment(Evidence):
    kind: Literal["question", "dispute", "reply", "withdraw"]
    target: str
    about: str | None = None
    ask_kind: (
        Literal[
            "meaning",
            "system",
            "tables",
            "owner",
            "access",
            "origin",
            "rules",
            "unknown-name",
            "no-time",
            "lost-input",
            "unresolved",
            "conflict",
        ]
        | None
    ) = None
    settles: Literal["resolved", "rejected"] | None = None

    @model_validator(mode="after")
    def _fits_kind(self) -> Self:
        match self.kind, self.piece, self.about, self.ask_kind, self.settles:
            case "question", _, _, _, None:
                return self
            case "dispute" | "withdraw", str(), None, None, None:
                return self
            case "reply", str(), None, None, _:
                return self
            case "question", _, _, _, _:
                raise ValueError("a question takes no settles")
            case _:
                raise ValueError(
                    f"a {self.kind} needs the piece where the person says it, and takes no about or ask_kind"
                    + (", and no settles" if self.kind != "reply" else "")
                )


type Filled = Meaning | Thing | Link | Comment


class Picked(BaseModel):
    version: str
    piece: Piece
    said_at: datetime | None


def key(name: str) -> str:
    return "_:" + "".join(char if char.isalnum() else "-" for char in name.lower())


def ref(name: str) -> str:
    return name if name.startswith("urn:atlas:") else key(name)


def person(name: str) -> JsonValue:
    return {"@type": "prov:Person", "rdfs:label": name}


def stamp(when: datetime) -> JsonValue:
    return {"@type": "xsd:dateTime", "@value": when.isoformat()}


def version(workspace: Workspace, identifier: str) -> str:
    match latest(workspace, identifier):
        case None:
            raise ValueError(f"{identifier} was not read; read it with read_source or read_words first")
        case found:
            return str(found)


def first(workspace: Workspace, subject: URIRef, predicate: URIRef) -> object:
    return next((o for _, _, o, _ in workspace.quads(subject, predicate, None, None)), None)


def picked(workspace: Workspace, piece: str) -> Picked:
    identifier, number = piece.rsplit("#", 1)
    found = URIRef(version(workspace, identifier))
    cut = pieces_of(workspace, found)
    if int(number) > len(cut):
        raise ValueError(f"{identifier} has {len(cut)} pieces, not {number}")
    chosen = cut[int(number) - 1]
    match first(workspace, found, PROV.wasAttributedTo):
        case URIRef() as who if chosen.speaker is None:
            chosen = chosen.model_copy(update={"speaker": str(first(workspace, who, RDFS.label) or "") or None})
        case _:
            pass
    match first(workspace, found, PROV.generatedAtTime), chosen:
        case _, Piece(when=datetime() as when):
            said_at: datetime | None = when
        case Text() as dated, Piece(at=time() as at):
            said_at = datetime.fromisoformat(str(dated)) + timedelta(
                hours=at.hour, minutes=at.minute, seconds=at.second
            )
        case Text() as dated, _:
            said_at = datetime.fromisoformat(str(dated))
        case _:
            said_at = None
    return Picked(version=str(found), piece=chosen, said_at=said_at)


def based(form: Filled) -> list[str]:
    match form:
        case Evidence(based_on=found):
            return found
        case _:
            return []


def cited(workspace: Workspace, name: str) -> str:
    match latest(workspace, name):
        case None:
            return key(name)
        case found:
            return str(found)


def grounds(workspace: Workspace, form: Filled, found: Picked | None) -> dict[str, JsonValue]:
    match found:
        case Picked(version=source, piece=piece, said_at=said_at):
            selector: JsonValue = {"@type": "oa:TextQuoteSelector", "oa:exact": piece.text}
            selectors: JsonValue = (
                selector
                if piece.at is None
                else [
                    selector,
                    {
                        "@type": "oa:FragmentSelector",
                        "rdf:value": f"t={piece.at.isoformat()}",
                        "dct:conformsTo": "http://www.w3.org/TR/media-frags/",
                    },
                ]
            )
            ground: dict[str, JsonValue] = {
                "prov:wasDerivedFrom": {
                    "@type": "oa:SpecificResource",
                    "oa:hasSource": source,
                    "oa:hasSelector": selectors,
                }
            }
            said: dict[str, JsonValue] = {
                "prov:wasAttributedTo": person(piece.speaker) if piece.speaker else None,
                "prov:generatedAtTime": said_at.isoformat() if said_at else None,
            }
        case None:
            ground = {
                "prov:wasDerivedFrom": list[JsonValue](based(form)),
                "prov:wasAttributedTo": {"@type": "prov:SoftwareAgent"},
            }
            said = {}
    optional: dict[str, JsonValue] = {
        **said,
        "prov:wasQuotedFrom": [cited(workspace, name) for name in form.cites] or None,
        "prov:hadPrimarySource": cited(workspace, form.primary) if form.primary else None,
        "prov:wasRevisionOf": form.revises,
        "adms:status": "atlas:statement-state/unresolved" if form.unsure else None,
    }
    return {**ground, **{name: value for name, value in optional.items() if value is not None}}


def meaning_nodes(form: Meaning, text: str, also: list[str]) -> list[JsonValue]:
    node: dict[str, JsonValue] = {
        "@id": key(form.term),
        "@type": "skos:Concept",
        "skos:prefLabel": form.term,
        "skos:definition": text,
        "skos:altLabel": list[JsonValue](form.aliases) or None,
        "skos:notation": form.code,
        "skos:inScheme": key(form.code_list) if form.code_list else None,
    }
    named: list[JsonValue] = [
        {"@id": key(other), "@type": "skos:Concept", "skos:prefLabel": other, "skos:definition": text} for other in also
    ]
    return [{name: value for name, value in node.items() if value is not None}, *named]


def thing_nodes(form: Thing) -> list[JsonValue]:
    whole = f"{form.part_of}.{form.name}" if form.kind == "field" and form.part_of else form.name
    types: dict[str, JsonValue] = {
        "catalog": "dcat:Catalog",
        "dataset": ["dcat:Dataset", "schema:Dataset"],
        "service": "dcat:DataService",
        "table": "cr:RecordSet",
        "field": "cr:Field",
    }
    holders: dict[str, tuple[str, str]] = {
        "catalog": ("dcat:Catalog", "dcat:catalog"),
        "dataset": ("dcat:Catalog", "dcat:dataset"),
        "service": ("dcat:Catalog", "dcat:service"),
        "table": ("dcat:Dataset", "dct:hasPart"),
        "field": ("cr:RecordSet", "cr:field"),
    }
    node: dict[str, JsonValue] = {
        "@id": key(whole),
        "@type": types[form.kind],
        "rdfs:label": form.name,
        "dct:identifier": form.identifier,
        "prov:wasAttributedTo": {"@type": "prov:Agent", "rdfs:label": form.owner} if form.owner else None,
        "dct:conformsTo": [key(f"rule {rule}") for rule in form.rules] or None,
    }
    parent: list[JsonValue] = [{"@id": key(f"rule {rule}"), "dct:description": rule} for rule in form.rules]
    match form.part_of, holders[form.kind]:
        case str() as holder, (kind, link):
            parent.append(
                {
                    "@id": key(holder),
                    "@type": ["dcat:Dataset", "schema:Dataset"] if kind == "dcat:Dataset" else kind,
                    "rdfs:label": holder,
                    link: key(whole),
                }
            )
        case _:
            pass
    return [*parent, {name: value for name, value in node.items() if value is not None}]


def link_nodes(form: Link, text: str | None) -> list[JsonValue]:
    sources: list[JsonValue] = [ref(source) for source in form.sources]
    target = ref(form.to or "")
    match form.kind:
        case "same":
            return [{"@id": target, "prov:alternateOf": sources}]
        case "close":
            return [{"@id": target, "skos:closeMatch": sources}]
        case "about":
            return [{"@id": target, "dct:subject": sources}]
        case "read_by" | "made_by":
            step = key(f"step {form.step}")
            activity: dict[str, JsonValue] = {
                "@id": step,
                "@type": "prov:Activity",
                "rdfs:label": form.step,
                "prov:used": sources or None,
            }
            found: list[JsonValue] = [{name: value for name, value in activity.items() if value is not None}]
            return found if form.kind == "read_by" else [*found, {"@id": target, "prov:wasGeneratedBy": step}]
        case "derived" if form.step is None:
            return [{"@id": target, "prov:wasDerivedFrom": sources}]
        case _:
            step = key(f"step {form.step}")
            activity = {
                "@id": step,
                "@type": "prov:Activity",
                "rdfs:label": form.step,
                "prov:qualifiedAssociation": (
                    {"@type": "prov:Association", "prov:hadPlan": {"@type": "prov:Plan", "prov:value": text}}
                    if form.code and text
                    else None
                ),
            }
            return [
                {name: value for name, value in activity.items() if value is not None},
                {
                    "@id": target,
                    "prov:wasDerivedFrom": sources,
                    "prov:qualifiedDerivation": [
                        {"@type": "prov:Derivation", "prov:entity": source, "prov:hadActivity": step}
                        for source in sources
                    ],
                },
            ]


def comment_nodes(form: Comment, found: Picked | None) -> list[JsonValue]:
    match form.kind, found:
        case "withdraw", Picked(piece=Piece(speaker=str() as who, text=text), said_at=datetime() as when):
            activity: JsonValue = {
                "@type": "prov:Activity",
                "dct:description": text,
                "prov:endedAtTime": when.isoformat(),
                "prov:wasAssociatedWith": person(who),
            }
            return [{"@id": ref(form.target), "prov:wasInvalidatedBy": activity}]
        case "withdraw", _:
            raise ValueError(f"{form.piece} gives no speaker or no time; a withdrawal needs both")
        case "dispute" | "reply", Picked(piece=Piece(speaker=None)):
            raise ValueError(f"{form.piece} names no speaker; a {form.kind} needs the person's own words")
        case _:
            pass
    spoken = found if form.kind != "question" else None
    motive = {"question": "oa:questioning", "dispute": "oa:assessing", "reply": "oa:replying"}[form.kind]
    node: dict[str, JsonValue] = {
        "@type": "oa:Annotation",
        "oa:motivatedBy": motive,
        "oa:hasTarget": ref(form.target),
        "oa:bodyValue": spoken.piece.text if spoken else None,
        "dct:subject": ref(form.about) if form.about else None,
        "dct:type": {"@type": "skos:Concept", "skos:notation": form.ask_kind} if form.ask_kind else None,
        "dct:creator": person(spoken.piece.speaker) if spoken and spoken.piece.speaker else None,
        "dct:created": stamp(spoken.said_at) if spoken and spoken.said_at else None,
        "adms:status": f"atlas:statement-state/{form.settles}" if form.settles else None,
    }
    return [{name: value for name, value in node.items() if value is not None}]


def graph_of(workspace: Workspace, form: Filled, known: list[str] | None = None) -> JsonValue:
    found = picked(workspace, form.piece) if form.piece else None
    text = found.piece.text if found else None
    match form:
        case Meaning():
            nodes = meaning_nodes(form, text or "", others(form, text or "", known or []))
        case Thing():
            nodes = thing_nodes(form)
        case Link():
            nodes = link_nodes(form, text)
        case Comment():
            nodes = comment_nodes(form, found)
    return {"@id": "_:statement", **grounds(workspace, form, found), "@graph": nodes}


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def holds(quote: str, term: str) -> bool:
    found, wanted = tokens(quote), tokens(term)
    return bool(wanted) and any(found[at : at + len(wanted)] == wanted for at in range(len(found)))


def others(form: Meaning, quote: str, known: list[str]) -> list[str]:
    taken = {key(form.term), *(key(alias) for alias in form.aliases)}
    found: dict[str, str] = {}
    for term in sorted(known, key=str.casefold):
        if key(term) not in taken and key(term) not in found and holds(quote, term):
            found[key(term)] = term
    return list(found.values())


def term_of(form: Filled) -> list[str]:
    match form:
        case Meaning(term=term):
            return [term]
        case _:
            return []


def label_of(value: object) -> list[str]:
    match value:
        case Text():
            return [str(value)]
        case _:
            return []


def terms_in(workspace: Workspace, forms: list[Filled]) -> list[str]:
    stored = {found for _, _, o, _ in workspace.quads(None, SKOS.prefLabel, None, None) for found in label_of(o)}
    return sorted(stored | {term for form in forms for term in term_of(form)})


def stored_names(workspace: Workspace, labels: dict[str, str]) -> set[str]:
    named = {
        key(found)
        for predicate in (RDFS.label, SKOS.prefLabel, SKOS.altLabel)
        for _, _, o, _ in workspace.quads(None, predicate, None, None)
        for found in label_of(o)
    }
    return named | set(labels)


def exists(workspace: Workspace, iri: str) -> bool:
    node = URIRef(iri)
    return bool(workspace.quads(node, None, None, None) or workspace.quads(None, None, None, node))


def made(form: Filled) -> list[str]:
    match form:
        case Meaning(term=term, aliases=aliases):
            return [key(term), *(key(alias) for alias in aliases)]
        case Thing(kind="field", part_of=str() as holder, name=name):
            return [key(f"{holder}.{name}")]
        case Thing(name=name):
            return [key(name)]
        case Link(step=str() as step):
            return [key(step)]
        case _:
            return []


def in_piece(form: Filled) -> dict[str, list[str]]:
    match form:
        case Meaning():
            return {
                "term": [form.term],
                "alias": form.aliases,
                "code": [form.code] if form.code else [],
                "code_list": [form.code_list] if form.code_list else [],
            }
        case Thing(piece=str()):
            return {
                "name": [form.name],
                "identifier": [form.identifier] if form.identifier else [],
                "owner": [form.owner] if form.owner else [],
                "rule": form.rules,
            }
        case _:
            return {}


def referred(form: Filled) -> dict[str, list[str]]:
    match form:
        case Thing(piece=None):
            return {"name": [form.name], "part_of": [form.part_of] if form.part_of else []}
        case Thing():
            return {"part_of": [form.part_of] if form.part_of else []}
        case Link():
            return {
                "to": [form.to] if form.to else [],
                "source": form.sources,
                "step": [form.step] if form.step else [],
            }
        case Comment():
            return {"target": [form.target], "about": [form.about] if form.about else []}
        case _:
            return {}


def untraced(workspace: Workspace, form: Filled, known: set[str], text: str | None) -> list[str]:
    held = words(text or "")
    lost = [
        f"{field} {value!r} is not in piece {form.piece}" if text is not None else f"{field} {value!r} needs a piece"
        for field, values in in_piece(form).items()
        for value in values
        if text is None or words(value) not in held
    ]
    lost += [
        f"{field} {value!r} is not in the piece, not stored and not made in this call"
        for field, values in referred(form).items()
        for value in values
        if not (exists(workspace, value) if value.startswith("urn:atlas:") else key(value) in known)
        and (text is None or words(value) not in held)
    ]
    lost += [
        f"{field} {value!r} is not a read source and not in the piece"
        for field, values in {"cites": form.cites, "primary": [form.primary] if form.primary else []}.items()
        for value in values
        if latest(workspace, value) is None and (text is None or words(value) not in held)
    ]
    lost += [
        f"{field} {value!r} is not a stored statement"
        for field, values in {"based_on": based(form), "revises": [form.revises] if form.revises else []}.items()
        for value in values
        if not exists(workspace, value)
    ]
    return lost


def traced(workspace: Workspace, forms: list[Filled], labels: dict[str, str]) -> list[Picked | None]:
    stored = stored_names(workspace, labels)
    found: list[Picked | None] = []
    lost: list[str] = []
    for index, form in enumerate(forms):
        try:
            chosen = picked(workspace, form.piece) if form.piece else None
        except ValueError as error:
            lost.append(f"form {index}: {error}")
            found.append(None)
            continue
        found.append(chosen)
        known = stored | {name for other, filled in enumerate(forms) if other != index for name in made(filled)}
        lost += [
            f"form {index}: {why}" for why in untraced(workspace, form, known, chosen.piece.text if chosen else None)
        ]
    match lost:
        case []:
            return found
        case _:
            raise ValueError("nothing written. " + "; ".join(lost))


def undated(form: Filled, found: Picked | None, index: int) -> list[JsonValue]:
    match form, found:
        case Comment(kind="dispute"), Picked(said_at=None, piece=Piece(speaker=str() as who)):
            return [
                {
                    "@id": f"_:statement-{index}-time",
                    "prov:wasDerivedFrom": [f"_:statement-{index}"],
                    "prov:wasAttributedTo": {"@type": "prov:SoftwareAgent"},
                    "@graph": [
                        {
                            "@type": "oa:Annotation",
                            "oa:motivatedBy": "oa:questioning",
                            "oa:hasTarget": f"_:statement-{index}",
                            "oa:bodyValue": f"The source gives no date for the dispute by {who}. When was it said?",
                            "dct:type": {"@type": "skos:Concept", "skos:notation": "no-time"},
                        }
                    ],
                }
            ]
        case _:
            return []


def fingerprint(form: Filled, found: Picked | None) -> str:
    return digest(form.model_dump_json() + (found.version if found else ""))


def recorded(workspace: Workspace, forms: list[Filled]) -> Written:
    path = workspace.root / "labels.json"
    labels: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}
    seen_path = workspace.root / "forms.json"
    seen: dict[str, str] = json.loads(seen_path.read_text()) if seen_path.exists() else {}
    found = traced(workspace, forms, labels)
    prints = [fingerprint(form, chosen) for form, chosen in zip(forms, found, strict=True)]
    again = {index: seen[mark] for index, mark in enumerate(prints) if mark in seen and exists(workspace, seen[mark])}
    fresh_ones = [index for index, mark in enumerate(prints) if index not in again and mark not in prints[:index]]
    known = terms_in(workspace, forms)
    graphs = [
        item
        for index in fresh_ones
        if isinstance(graph := graph_of(workspace, forms[index], known), dict)
        for item in [{**graph, "@id": f"_:statement-{index}"}, *undated(forms[index], found[index], index)]
    ]
    written = (
        write(workspace, model.Document.model_validate({"@context": {}, "@graph": graphs}).graph, labels=labels)
        if graphs
        else Written(graphs=[], labels={})
    )
    kept = {name: iri for name, iri in written.labels.items() if not name.startswith("_:statement-")}
    path.write_text(json.dumps({**labels, **kept}, ensure_ascii=False, indent=1))
    ids = {outcome.label: outcome.id for outcome in written.graphs if outcome.id and outcome.outcome != "refused"}
    marks = {prints[index]: ids[f"_:statement-{index}"] for index in fresh_ones if f"_:statement-{index}" in ids}
    seen_path.write_text(json.dumps({**seen, **marks}, indent=1))
    repeated = [
        Outcome(label=f"_:statement-{index}", id=statement, outcome="unchanged") for index, statement in again.items()
    ]
    return written.model_copy(update={"graphs": [*written.graphs, *repeated]})
