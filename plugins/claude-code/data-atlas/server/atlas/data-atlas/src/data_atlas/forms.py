import json
from datetime import datetime, time
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, JsonValue, model_validator

from data_atlas import model
from data_atlas.sources import latest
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
    says: Literal["definition", "note"] | None = None
    aliases: list[str] = []
    code: str | None = None
    code_list: str | None = None

    @model_validator(mode="after")
    def _from_the_quote(self) -> Self:
        if self.says is None and self.code is None:
            raise ValueError("set says to definition or note, or give a code")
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
            case "dispute" | "withdraw", None, None, None if signed and self.text:
                return self
            case "reply", None, None, _ if signed:
                return self
            case "question", _, _, _:
                raise ValueError("a question takes no settles")
            case "reply", _, _, _:
                raise ValueError("a reply needs said_by and said_at, and takes no about or ask_kind")
            case _:
                raise ValueError(
                    f"a {self.kind} needs text, said_by and said_at, and takes no about, ask_kind or settles"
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


def meaning_nodes(form: Meaning) -> list[JsonValue]:
    node: dict[str, JsonValue] = {
        "@id": key(form.term),
        "@type": "skos:Concept",
        "skos:prefLabel": form.term,
        "skos:definition": form.quote if form.says == "definition" else None,
        "skos:note": form.quote if form.says == "note" else None,
        "skos:altLabel": list[JsonValue](form.aliases) or None,
        "skos:notation": form.code,
        "skos:inScheme": key(form.code_list) if form.code_list else None,
    }
    return [{name: value for name, value in node.items() if value is not None}]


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


def graph_of(workspace: Workspace, form: Meaning | Thing | Link | Comment) -> JsonValue:
    match form:
        case Meaning():
            nodes = meaning_nodes(form)
        case Thing():
            nodes = thing_nodes(form)
        case Link():
            nodes = link_nodes(form)
        case Comment():
            nodes = comment_nodes(form)
    return {"@id": "_:statement", **grounds(workspace, form), "@graph": nodes}


def recorded(workspace: Workspace, forms: list[Meaning | Thing | Link | Comment]) -> Written:
    path = workspace.root / "labels.json"
    labels: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}
    graphs = [
        {**graph, "@id": f"_:statement-{index}"}
        for index, form in enumerate(forms)
        if isinstance(graph := graph_of(workspace, form), dict)
    ]
    written = write(workspace, model.Document.model_validate({"@context": {}, "@graph": graphs}).graph, labels=labels)
    kept = {name: iri for name, iri in written.labels.items() if not name.startswith("_:statement-")}
    path.write_text(json.dumps({**labels, **kept}, ensure_ascii=False, indent=1))
    return written
