from enum import StrEnum
from typing import Annotated, Literal, Self, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import ErrorDetails

from data_atlas import export
from data_atlas.model import (
    NamedGraph,
    OaMotivation,
    SchemaActionStatus,
    Terms,
    Texts,
    Times,
)


class Open(StrEnum):
    UNRESOLVED = "atlas:statement-state/unresolved"


class Closing(StrEnum):
    RESOLVED = "atlas:statement-state/resolved"
    REJECTED = "atlas:statement-state/rejected"


type Many[T] = T | list[T]
type Ref = str | Item
type Refs = Many[Ref] | None
type RefList = list[Ref] | None


class Sealed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True, serialize_by_alias=True)


class Closed(Sealed):
    node_id: str | None = Field(default=None, alias="@id")


class Labelled(Closed):
    rdfs_label: Texts = Field(default=None, alias="rdfs:label")
    rdfs_comment: Texts = Field(default=None, alias="rdfs:comment")


class Annotation(Closed):
    types: Many[Literal["oa:Annotation"]] = Field(alias="@type")
    oa_motivated_by: Many[OaMotivation] = Field(alias="oa:motivatedBy")
    oa_has_target: Refs = Field(default=None, alias="oa:hasTarget")
    oa_has_body: Refs = Field(default=None, alias="oa:hasBody")
    oa_body_value: Texts = Field(default=None, alias="oa:bodyValue")
    dct_creator: Refs = Field(default=None, alias="dct:creator")
    dct_created: Texts = Field(default=None, alias="dct:created")
    dct_subject: Refs = Field(default=None, alias="dct:subject")
    dct_type: Refs = Field(default=None, alias="dct:type")
    dct_description: Texts = Field(default=None, alias="dct:description")
    adms_status: Many[Closing] | None = Field(default=None, alias="adms:status")

    @model_validator(mode="after")
    def _status_only_on_replies(self) -> Self:
        match self.adms_status, self.oa_motivated_by:
            case None, _:
                return self
            case _, OaMotivation.REPLYING:
                return self
            case _, list() as motives if OaMotivation.REPLYING in motives:
                return self
            case _:
                raise ValueError("adms:status belongs only on an annotation motivated by oa:replying")


class SpecificResource(Closed):
    types: Many[Literal["oa:SpecificResource"]] = Field(alias="@type")
    oa_has_source: Refs = Field(alias="oa:hasSource")
    oa_has_selector: Refs = Field(default=None, alias="oa:hasSelector")


class TextQuoteSelector(Closed):
    types: Many[Literal["oa:TextQuoteSelector"]] = Field(alias="@type")
    oa_exact: Texts = Field(alias="oa:exact")
    oa_prefix: Texts = Field(default=None, alias="oa:prefix")
    oa_suffix: Texts = Field(default=None, alias="oa:suffix")


class TextPositionSelector(Closed):
    types: Many[Literal["oa:TextPositionSelector"]] = Field(alias="@type")
    oa_start: Texts = Field(alias="oa:start")
    oa_end: Texts = Field(alias="oa:end")


class FragmentSelector(Closed):
    types: Many[Literal["oa:FragmentSelector"]] = Field(alias="@type")
    rdf_value: Texts = Field(alias="rdf:value")
    dct_conforms_to: Refs = Field(default=None, alias="dct:conformsTo")


class TextualBody(Closed):
    types: Many[Literal["oa:TextualBody"]] = Field(alias="@type")
    rdf_value: Texts = Field(alias="rdf:value")
    dct_language: Refs = Field(default=None, alias="dct:language")
    dct_format: Refs = Field(default=None, alias="dct:format")


class Activity(Labelled):
    types: Many[Literal["prov:Activity"]] = Field(alias="@type")
    dct_description: Texts = Field(default=None, alias="dct:description")
    dct_type: Refs = Field(default=None, alias="dct:type")
    prov_started_at_time: Times = Field(default=None, alias="prov:startedAtTime")
    prov_ended_at_time: Times = Field(default=None, alias="prov:endedAtTime")
    prov_used: Refs = Field(default=None, alias="prov:used")
    prov_was_associated_with: Refs = Field(default=None, alias="prov:wasAssociatedWith")
    prov_qualified_association: Refs = Field(default=None, alias="prov:qualifiedAssociation")
    schema_action_status: Many[SchemaActionStatus] | None = Field(default=None, alias="schema:actionStatus")
    schema_error: Texts = Field(default=None, alias="schema:error")


class Association(Closed):
    types: Many[Literal["prov:Association"]] = Field(alias="@type")
    prov_agent: Refs = Field(default=None, alias="prov:agent")
    prov_had_plan: Refs = Field(default=None, alias="prov:hadPlan")
    prov_had_role: Refs = Field(default=None, alias="prov:hadRole")


class Derivation(Closed):
    types: Many[Literal["prov:Derivation"]] = Field(alias="@type")
    prov_entity: Refs = Field(alias="prov:entity")
    prov_had_activity: Refs = Field(default=None, alias="prov:hadActivity")
    prov_had_role: Refs = Field(default=None, alias="prov:hadRole")


class Plan(Labelled):
    types: Many[Literal["prov:Plan"]] = Field(alias="@type")
    prov_value: Texts = Field(default=None, alias="prov:value")
    dct_description: Texts = Field(default=None, alias="dct:description")


class Agent(Labelled):
    types: Many[Literal["prov:Agent", "prov:Person", "prov:Organization", "prov:SoftwareAgent"]] = Field(alias="@type")
    skos_alt_label: Texts = Field(default=None, alias="skos:altLabel")
    prov_acted_on_behalf_of: Refs = Field(default=None, alias="prov:actedOnBehalfOf")


class Thing(Labelled):
    types: Many[str] | None = Field(default=None, alias="@type")
    rdfs_see_also: Refs = Field(default=None, alias="rdfs:seeAlso")

    prov_was_attributed_to: Refs = Field(default=None, alias="prov:wasAttributedTo")
    prov_was_derived_from: Refs = Field(default=None, alias="prov:wasDerivedFrom")
    prov_was_quoted_from: Refs = Field(default=None, alias="prov:wasQuotedFrom")
    prov_had_primary_source: Refs = Field(default=None, alias="prov:hadPrimarySource")
    prov_was_revision_of: Refs = Field(default=None, alias="prov:wasRevisionOf")
    prov_alternate_of: Refs = Field(default=None, alias="prov:alternateOf")
    prov_specialization_of: Refs = Field(default=None, alias="prov:specializationOf")
    prov_was_generated_by: Refs = Field(default=None, alias="prov:wasGeneratedBy")
    prov_was_invalidated_by: Refs = Field(default=None, alias="prov:wasInvalidatedBy")
    prov_qualified_derivation: Refs = Field(default=None, alias="prov:qualifiedDerivation")
    prov_at_location: Refs = Field(default=None, alias="prov:atLocation")
    prov_generated_at_time: Times = Field(default=None, alias="prov:generatedAtTime")

    dcat_catalog: Refs = Field(default=None, alias="dcat:catalog")
    dcat_dataset: Refs = Field(default=None, alias="dcat:dataset")
    dcat_service: Refs = Field(default=None, alias="dcat:service")
    dcat_resource: Refs = Field(default=None, alias="dcat:resource")
    dcat_serves_dataset: Refs = Field(default=None, alias="dcat:servesDataset")
    dcat_endpoint_url: Refs = Field(default=None, alias="dcat:endpointURL")
    dcat_endpoint_description: Refs = Field(default=None, alias="dcat:endpointDescription")
    dcat_landing_page: Refs = Field(default=None, alias="dcat:landingPage")
    dcat_theme: Refs = Field(default=None, alias="dcat:theme")
    dcat_keyword: Texts = Field(default=None, alias="dcat:keyword")
    dcat_version: Texts = Field(default=None, alias="dcat:version")

    skos_pref_label: Texts = Field(default=None, alias="skos:prefLabel")
    skos_alt_label: Texts = Field(default=None, alias="skos:altLabel")
    skos_hidden_label: Texts = Field(default=None, alias="skos:hiddenLabel")
    skos_notation: Texts = Field(default=None, alias="skos:notation")
    skos_definition: Texts = Field(default=None, alias="skos:definition")
    skos_note: Texts = Field(default=None, alias="skos:note")
    skos_scope_note: Texts = Field(default=None, alias="skos:scopeNote")
    skos_editorial_note: Texts = Field(default=None, alias="skos:editorialNote")
    skos_example: Texts = Field(default=None, alias="skos:example")
    skos_in_scheme: Refs = Field(default=None, alias="skos:inScheme")
    skos_has_top_concept: Refs = Field(default=None, alias="skos:hasTopConcept")
    skos_top_concept_of: Refs = Field(default=None, alias="skos:topConceptOf")
    skos_broader: Refs = Field(default=None, alias="skos:broader")
    skos_narrower: Refs = Field(default=None, alias="skos:narrower")
    skos_related: Refs = Field(default=None, alias="skos:related")
    skos_exact_match: Refs = Field(default=None, alias="skos:exactMatch")
    skos_close_match: Refs = Field(default=None, alias="skos:closeMatch")
    skos_broad_match: Refs = Field(default=None, alias="skos:broadMatch")
    skos_narrow_match: Refs = Field(default=None, alias="skos:narrowMatch")
    skos_related_match: Refs = Field(default=None, alias="skos:relatedMatch")
    skos_member: Refs = Field(default=None, alias="skos:member")
    skos_member_list: RefList = Field(default=None, alias="skos:memberList")

    dct_title: Texts = Field(default=None, alias="dct:title")
    dct_description: Texts = Field(default=None, alias="dct:description")
    dct_identifier: Texts = Field(default=None, alias="dct:identifier")
    dct_created: Texts = Field(default=None, alias="dct:created")
    dct_modified: Texts = Field(default=None, alias="dct:modified")
    dct_creator: Refs = Field(default=None, alias="dct:creator")
    dct_source: Refs = Field(default=None, alias="dct:source")
    dct_subject: Refs = Field(default=None, alias="dct:subject")
    dct_references: Refs = Field(default=None, alias="dct:references")
    dct_conforms_to: Refs = Field(default=None, alias="dct:conformsTo")
    dct_language: Refs = Field(default=None, alias="dct:language")
    dct_format: Refs = Field(default=None, alias="dct:format")
    dct_type: Refs = Field(default=None, alias="dct:type")
    dct_has_part: Refs = Field(default=None, alias="dct:hasPart")
    dct_is_part_of: Refs = Field(default=None, alias="dct:isPartOf")

    cr_record_set: Refs = Field(default=None, alias="cr:recordSet")
    cr_field: Refs = Field(default=None, alias="cr:field")
    cr_sub_field: Refs = Field(default=None, alias="cr:subField")
    cr_parent_field: Refs = Field(default=None, alias="cr:parentField")
    cr_data_type: Refs = Field(default=None, alias="cr:dataType")
    cr_key: Refs = Field(default=None, alias="cr:key")
    cr_references: Refs = Field(default=None, alias="cr:references")
    cr_source: Refs = Field(default=None, alias="cr:source")
    cr_repeated: Texts = Field(default=None, alias="cr:repeated")
    cr_equivalent_property: Refs = Field(default=None, alias="cr:equivalentProperty")

    owl_different_from: Refs = Field(default=None, alias="owl:differentFrom")

    @field_validator("types")
    @classmethod
    def _no_kind_types(cls, value: Many[str] | None) -> Many[str] | None:
        match value:
            case None:
                names: list[str] = []
            case str():
                names = [value]
            case list():
                names = value
        taken = sorted(name for name in names if expanded(name) in {expanded(kind) for kind in kinds()})
        if taken:
            raise ValueError(f"{', '.join(taken)} must be written as the compact type on its own node kind")
        return value

    @model_validator(mode="after")
    def _dataset_types_paired(self) -> Self:
        Terms.model_validate({"@type": self.types})
        return self


def kinds() -> dict[str, str]:
    return {
        "oa:Annotation": "annotation",
        "oa:SpecificResource": "specific resource",
        "oa:TextQuoteSelector": "text quote selector",
        "oa:TextPositionSelector": "text position selector",
        "oa:FragmentSelector": "fragment selector",
        "oa:TextualBody": "textual body",
        "prov:Activity": "activity",
        "prov:Association": "association",
        "prov:Derivation": "derivation",
        "prov:Plan": "plan",
        "prov:Agent": "agent",
        "prov:Person": "agent",
        "prov:Organization": "agent",
        "prov:SoftwareAgent": "agent",
    }


def expanded(name: str) -> str:
    prefix, _, rest = name.partition(":")
    return export.prefixes().get(prefix, f"{prefix}:") + rest if rest else name


def type_names(value: object) -> list[str]:
    match value:
        case str():
            return [value]
        case list():
            return [str(name) for name in cast(list[object], value)]
        case _:
            return []


def kind_of(value: object) -> str:
    match value:
        case dict():
            names = type_names(cast(dict[str, object], value).get("@type"))
        case BaseModel():
            names = type_names(cast(object, getattr(value, "types", None)))
        case _:
            names = []
    return next((kinds()[name] for name in names if name in kinds()), "thing")


type Item = Annotated[
    Annotated[Annotation, Tag("annotation")]
    | Annotated[SpecificResource, Tag("specific resource")]
    | Annotated[TextQuoteSelector, Tag("text quote selector")]
    | Annotated[TextPositionSelector, Tag("text position selector")]
    | Annotated[FragmentSelector, Tag("fragment selector")]
    | Annotated[TextualBody, Tag("textual body")]
    | Annotated[Activity, Tag("activity")]
    | Annotated[Association, Tag("association")]
    | Annotated[Derivation, Tag("derivation")]
    | Annotated[Plan, Tag("plan")]
    | Annotated[Agent, Tag("agent")]
    | Annotated[Thing, Tag("thing")],
    Discriminator(kind_of),
]


class Statement(Sealed):
    node_id: str = Field(alias="@id")
    graph: list[Item] = Field(alias="@graph")
    prov_was_attributed_to: Refs = Field(default=None, alias="prov:wasAttributedTo")
    prov_was_derived_from: Refs = Field(default=None, alias="prov:wasDerivedFrom")
    prov_was_quoted_from: Refs = Field(default=None, alias="prov:wasQuotedFrom")
    prov_had_primary_source: Refs = Field(default=None, alias="prov:hadPrimarySource")
    prov_was_revision_of: Refs = Field(default=None, alias="prov:wasRevisionOf")
    prov_generated_at_time: Times = Field(default=None, alias="prov:generatedAtTime")
    dct_description: Texts = Field(default=None, alias="dct:description")
    adms_status: Open | None = Field(default=None, alias="adms:status")


def problems(graph: NamedGraph) -> list[str]:
    try:
        Statement.model_validate(graph.model_dump(mode="json", by_alias=True, exclude_none=True))
    except ValidationError as error:
        return [said(error_detail) for error_detail in error.errors(include_url=False)]
    return []


def said(detail: ErrorDetails) -> str:
    path = [str(part) for part in detail["loc"]]
    kind = next((part for part in reversed(path[:-1]) if part in set(kinds().values()) | {"thing"}), "statement")
    where = ".".join(part for part in path if part not in set(kinds().values()) | {"thing"} and not part.isidentifier())
    match detail["type"]:
        case "extra_forbidden":
            return f"{path[-1]} does not belong on a {kind} (at {where or 'the statement'})"
        case _:
            return f"{where or 'the statement'}: {detail['msg']}"
