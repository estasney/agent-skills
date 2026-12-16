import json
import re
from datetime import datetime, time
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, JsonValue, model_validator
from rdflib import Literal as Text
from rdflib.namespace import SKOS

from data_atlas import model
from data_atlas.sources import latest, snapshot_key
from data_atlas.store import Workspace
from data_atlas.write import Written, write


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def words(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def missing_words(quote: str, named: dict[str, list[str]]) -> list[str]:
    held = words(quote)
    return [f"{field} {value!r}" for field, values in named.items() for value in values if words(value) not in held]


class Ground(Form):
    at: time | None = None
    cites: list[str] = []
    primary: str | None = None
    revises: str | None = None
    unsure: bool = False
    said_by: str | None = None
    said_at: datetime | None = None


class Quoted(Ground):
    source: str
    quote: str


class Evidence(Ground):
    source: str | None = None
    quote: str | None = None
    based_on: list[str] = []

    @model_validator(mode="after")
    def _one_ground(self) -> Self:
        match self.source, self.quote, self.based_on:
            case str(), str(), []:
                return self
            case None, None, [_, *_]:
                return self
            case _:
                raise ValueError("give source and quote, or based_on statement ids, not both")


class Meaning(Quoted):
    term: str
    aliases: list[str] = []
    code: str | None = None
    code_list: str | None = None

    @model_validator(mode="after")
    def _from_the_quote(self) -> Self:
        named = {"term": [self.term], "alias": self.aliases, "code": [self.code] if self.code else []}
        match missing_words(self.quote, named):
            case []:
                return self
            case lost:
                raise ValueError(f"not in the quote: {', '.join(lost)}. Quote the words that hold them")


class Thing(Evidence):
    name: str
    kind: Literal["catalog", "dataset", "service", "table", "field"]
    part_of: str | None = None
    identifier: str | None = None
    description: str | None = None
    owner: str | None = None
    rules: list[str] = []

    @model_validator(mode="after")
    def _field_in_table(self) -> Self:
        match self.kind, self.part_of:
            case "field", None:
                raise ValueError("a field needs part_of, the table that holds it")
            case _:
                pass
        named = {"name": [self.name], "description": [self.description] if self.description else []}
        match self.quote, missing_words(self.quote or "", named):
            case None, _:
                return self
            case _, []:
                return self
            case _, lost:
                raise ValueError(f"not in the quote: {', '.join(lost)}. Quote the words that hold them")


class Link(Evidence):
    kind: Literal["derived", "same", "close", "about", "read_by", "made_by"]
    to: str | None = None
    sources: list[str] = []
    step: str | None = None
    step_does: str | None = None
    code: str | None = None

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
        match self.kind, self.step, self.step_does, self.code, self.sources:
            case "read_by", str(), _, _, [_, *_]:
                return self
            case "made_by", str(), _, _, []:
                return self
            case "read_by" | "made_by", _, _, _, _:
                raise ValueError("read_by needs step and sources; made_by needs step and no sources")
            case _, _, _, _, []:
                raise ValueError("this link kind needs sources")
            case "derived", _, _, _, _:
                return self
            case _, None, None, None, _:
                return self
            case _:
                raise ValueError("step, step_does and code belong only on derived, read_by and made_by links")


class Comment(Evidence):
    kind: Literal["question", "dispute", "reply", "withdraw"]
    target: str
    text: str | None = None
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
        signed = self.said_by is not None and self.said_at is not None
        match self.kind, self.about, self.ask_kind, self.settles:
            case "question", _, _, None:
                return self
            case "dispute", None, None, None if self.said_by is not None and self.text:
                return self
            case "withdraw", None, None, None if signed and self.text:
                return self
            case "reply", None, None, _ if signed:
                return self
            case "question", _, _, _:
                raise ValueError("a question takes no settles")
            case "reply", _, _, _:
                raise ValueError("a reply needs said_by and said_at, and takes no about or ask_kind")
            case _:
                raise ValueError(
                    f"a {self.kind} needs text and said_by, a withdraw also said_at, and takes no about, ask_kind or settles"
                )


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


def cited(workspace: Workspace, name: str) -> str:
    match latest(workspace, name):
        case None:
            return key(name)
        case found:
            return str(found)


def grounds(workspace: Workspace, form: Quoted | Evidence) -> dict[str, JsonValue]:
    match form:
        case Quoted(source=source, quote=quote) | Evidence(source=str() as source, quote=str() as quote):
            selector: JsonValue = {"@type": "oa:TextQuoteSelector", "oa:exact": quote}
            selectors: JsonValue = (
                selector
                if form.at is None
                else [
                    selector,
                    {
                        "@type": "oa:FragmentSelector",
                        "rdf:value": f"t={form.at.isoformat()}",
                        "dct:conformsTo": "http://www.w3.org/TR/media-frags/",
                    },
                ]
            )
            found: dict[str, JsonValue] = {
                "prov:wasDerivedFrom": {
                    "@type": "oa:SpecificResource",
                    "oa:hasSource": version(workspace, source),
                    "oa:hasSelector": selectors,
                }
            }
        case Evidence(based_on=based_on):
            found = {
                "prov:wasDerivedFrom": list[JsonValue](based_on),
                "prov:wasAttributedTo": {"@type": "prov:SoftwareAgent"},
            }
    optional: dict[str, JsonValue] = {
        "prov:wasAttributedTo": person(form.said_by) if form.said_by else None,
        "prov:generatedAtTime": form.said_at.isoformat() if form.said_at else None,
        "prov:wasQuotedFrom": [cited(workspace, name) for name in form.cites] or None,
        "prov:hadPrimarySource": cited(workspace, form.primary) if form.primary else None,
        "prov:wasRevisionOf": form.revises,
        "adms:status": "atlas:statement-state/unresolved" if form.unsure else None,
    }
    return {**found, **{name: value for name, value in optional.items() if value is not None}}


def meaning_nodes(form: Meaning, also: list[str]) -> list[JsonValue]:
    node: dict[str, JsonValue] = {
        "@id": key(form.term),
        "@type": "skos:Concept",
        "skos:prefLabel": form.term,
        "skos:definition": form.quote,
        "skos:altLabel": list[JsonValue](form.aliases) or None,
        "skos:notation": form.code,
        "skos:inScheme": key(form.code_list) if form.code_list else None,
    }
    named: list[JsonValue] = [
        {"@id": key(other), "@type": "skos:Concept", "skos:prefLabel": other, "skos:definition": form.quote}
        for other in also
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
        "dct:description": form.description,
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


def link_nodes(form: Link) -> list[JsonValue]:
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
                "dct:description": form.step_does,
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
                "dct:description": form.step_does,
                "prov:qualifiedAssociation": (
                    {"@type": "prov:Association", "prov:hadPlan": {"@type": "prov:Plan", "prov:value": form.code}}
                    if form.code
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


def comment_nodes(form: Comment) -> list[JsonValue]:
    match form.kind, form.said_by, form.said_at:
        case "withdraw", str() as who, datetime() as when:
            activity: JsonValue = {
                "@type": "prov:Activity",
                "dct:description": form.text,
                "prov:endedAtTime": when.isoformat(),
                "prov:wasAssociatedWith": person(who),
            }
            return [{"@id": ref(form.target), "prov:wasInvalidatedBy": activity}]
        case _:
            pass
    motive = {"question": "oa:questioning", "dispute": "oa:assessing", "reply": "oa:replying"}[form.kind]
    node: dict[str, JsonValue] = {
        "@type": "oa:Annotation",
        "oa:motivatedBy": motive,
        "oa:hasTarget": ref(form.target),
        "oa:bodyValue": form.text,
        "dct:subject": ref(form.about) if form.about else None,
        "dct:type": {"@type": "skos:Concept", "skos:notation": form.ask_kind} if form.ask_kind else None,
        "dct:creator": person(form.said_by) if form.said_by and form.kind != "question" else None,
        "dct:created": stamp(form.said_at) if form.said_at and form.kind != "question" else None,
        "adms:status": f"atlas:statement-state/{form.settles}" if form.settles else None,
    }
    return [{name: value for name, value in node.items() if value is not None}]


def graph_of(workspace: Workspace, form: Meaning | Thing | Link | Comment, known: list[str] | None = None) -> JsonValue:
    match form:
        case Meaning():
            nodes = meaning_nodes(form, others(form, known or []))
        case Thing():
            nodes = thing_nodes(form)
        case Link():
            nodes = link_nodes(form)
        case Comment():
            nodes = comment_nodes(form)
    return {"@id": "_:statement", **grounds(workspace, form), "@graph": nodes}


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def holds(quote: str, term: str) -> bool:
    found, wanted = tokens(quote), tokens(term)
    return bool(wanted) and any(found[at : at + len(wanted)] == wanted for at in range(len(found)))


def others(form: Meaning, known: list[str]) -> list[str]:
    taken = {key(form.term), *(key(alias) for alias in form.aliases)}
    found: dict[str, str] = {}
    for term in sorted(known, key=str.casefold):
        if key(term) not in taken and key(term) not in found and holds(form.quote, term):
            found[key(term)] = term
    return list(found.values())


def term_of(form: Meaning | Thing | Link | Comment) -> list[str]:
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


def terms_in(workspace: Workspace, forms: list[Meaning | Thing | Link | Comment]) -> list[str]:
    stored = {found for _, _, o, _ in workspace.quads(None, SKOS.prefLabel, None, None) for found in label_of(o)}
    return sorted(stored | {term for form in forms for term in term_of(form)})


def whole_line(workspace: Workspace, source: str, quote: str) -> str:
    text = workspace.snapshot(snapshot_key(version(workspace, source))) or ""
    wanted = words(quote)
    match [line.strip() for line in text.splitlines() if wanted and words(line) == wanted]:
        case [first, *_]:
            return first
        case _:
            raise ValueError(
                f"quote is not one whole line of {source}: {quote!r}. Copy the whole line or utterance, no more, no less"
            )


def fixed(workspace: Workspace, form: Meaning | Thing | Link | Comment) -> Meaning | Thing | Link | Comment:
    match form:
        case Quoted(source=source, quote=quote) | Evidence(source=str() as source, quote=str() as quote):
            return type(form).model_validate(
                {**form.model_dump(exclude_unset=True), "quote": whole_line(workspace, source, quote)}
            )
        case _:
            return form


def undated(form: Meaning | Thing | Link | Comment, index: int) -> list[JsonValue]:
    match form:
        case Comment(kind="dispute", said_at=None, said_by=str() as who):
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


def recorded(workspace: Workspace, forms: list[Meaning | Thing | Link | Comment]) -> Written:
    path = workspace.root / "labels.json"
    labels: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}
    forms = [fixed(workspace, form) for form in forms]
    known = terms_in(workspace, forms)
    graphs = [
        found
        for index, form in enumerate(forms)
        if isinstance(graph := graph_of(workspace, form, known), dict)
        for found in [{**graph, "@id": f"_:statement-{index}"}, *undated(form, index)]
    ]
    written = write(workspace, model.Document.model_validate({"@context": {}, "@graph": graphs}).graph, labels=labels)
    kept = {name: iri for name, iri in written.labels.items() if not name.startswith("_:statement-")}
    path.write_text(json.dumps({**labels, **kept}, ensure_ascii=False, indent=1))
    return written
