from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from pydantic.config import JsonDict


class ProvClass(StrEnum):
    ENTITY = "prov:Entity"
    ACTIVITY = "prov:Activity"
    AGENT = "prov:Agent"
    PERSON = "prov:Person"
    ORGANIZATION = "prov:Organization"
    SOFTWARE_AGENT = "prov:SoftwareAgent"
    PLAN = "prov:Plan"
    DERIVATION = "prov:Derivation"
    ASSOCIATION = "prov:Association"


class DcatClass(StrEnum):
    RESOURCE = "dcat:Resource"
    CATALOG = "dcat:Catalog"
    DATASET = "dcat:Dataset"
    DATA_SERVICE = "dcat:DataService"


class SkosClass(StrEnum):
    CONCEPT = "skos:Concept"
    CONCEPT_SCHEME = "skos:ConceptScheme"
    COLLECTION = "skos:Collection"
    ORDERED_COLLECTION = "skos:OrderedCollection"


class OaClass(StrEnum):
    ANNOTATION = "oa:Annotation"
    SPECIFIC_RESOURCE = "oa:SpecificResource"
    TEXTUAL_BODY = "oa:TextualBody"
    TEXT_QUOTE_SELECTOR = "oa:TextQuoteSelector"
    TEXT_POSITION_SELECTOR = "oa:TextPositionSelector"
    FRAGMENT_SELECTOR = "oa:FragmentSelector"


class OaMotivation(StrEnum):
    ASSESSING = "oa:assessing"
    BOOKMARKING = "oa:bookmarking"
    CLASSIFYING = "oa:classifying"
    COMMENTING = "oa:commenting"
    DESCRIBING = "oa:describing"
    EDITING = "oa:editing"
    HIGHLIGHTING = "oa:highlighting"
    IDENTIFYING = "oa:identifying"
    LINKING = "oa:linking"
    MODERATING = "oa:moderating"
    QUESTIONING = "oa:questioning"
    REPLYING = "oa:replying"
    TAGGING = "oa:tagging"


class CroissantClass(StrEnum):
    RECORD_SET = "cr:RecordSet"
    FIELD = "cr:Field"


class SchemaClass(StrEnum):
    DATASET = "schema:Dataset"


class SchemaActionStatus(StrEnum):
    ACTIVE = "schema:ActiveActionStatus"
    COMPLETED = "schema:CompletedActionStatus"
    FAILED = "schema:FailedActionStatus"
    POTENTIAL = "schema:PotentialActionStatus"


type KnownClass = ProvClass | DcatClass | SkosClass | OaClass | CroissantClass | SchemaClass
type Many[T] = T | list[T]
type Ref = str | Node
type Text = str | int | float | bool | LangString | TypedLiteral
type Types = Many[KnownClass | str] | None
type Refs = Many[Ref] | None
type RefList = list[Ref] | None
type Texts = Many[Text] | None
type Times = Many[datetime] | None
type Motivations = Many[OaMotivation | str] | None
type ActionStatuses = Many[SchemaActionStatus | str] | None


class LangString(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True, serialize_by_alias=True)

    value: str = Field(alias="@value")
    language: str = Field(alias="@language")
    direction: Literal["ltr", "rtl"] | None = Field(default=None, alias="@direction")


class TypedLiteral(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True, serialize_by_alias=True)

    value: str = Field(alias="@value")
    datatype: str = Field(alias="@type")


def _type_matches(*names: str) -> JsonDict:
    return {"anyOf": [{"enum": list(names)}, {"type": "array", "contains": {"enum": list(names)}}]}


def _paired_types(schema: JsonDict) -> None:
    dcat = ("dcat:Dataset", "http://www.w3.org/ns/dcat#Dataset")
    sdo = ("schema:Dataset", "https://schema.org/Dataset")
    schema["allOf"] = [
        {
            "if": {"required": ["@type"], "properties": {"@type": _type_matches(*one)}},
            "then": {"properties": {"@type": {"type": "array", "contains": {"enum": list(other)}}}},
        }
        for one, other in ((dcat, sdo), (sdo, dcat))
    ]


class Terms(BaseModel):
    model_config = ConfigDict(
        extra="allow",
        frozen=True,
        populate_by_name=True,
        serialize_by_alias=True,
        json_schema_extra=_paired_types,
    )

    types: Types = Field(default=None, alias="@type")

    rdfs_label: Texts = Field(default=None, alias="rdfs:label")
    rdfs_comment: Texts = Field(default=None, alias="rdfs:comment")
    rdfs_see_also: Refs = Field(default=None, alias="rdfs:seeAlso")
    rdf_value: Texts = Field(default=None, alias="rdf:value")

    prov_was_attributed_to: Refs = Field(default=None, alias="prov:wasAttributedTo")
    prov_was_derived_from: Refs = Field(default=None, alias="prov:wasDerivedFrom")
    prov_was_quoted_from: Refs = Field(default=None, alias="prov:wasQuotedFrom")
    prov_had_primary_source: Refs = Field(default=None, alias="prov:hadPrimarySource")
    prov_was_revision_of: Refs = Field(default=None, alias="prov:wasRevisionOf")
    prov_alternate_of: Refs = Field(default=None, alias="prov:alternateOf")
    prov_specialization_of: Refs = Field(default=None, alias="prov:specializationOf")
    prov_was_generated_by: Refs = Field(default=None, alias="prov:wasGeneratedBy")
    prov_was_invalidated_by: Refs = Field(default=None, alias="prov:wasInvalidatedBy")
    prov_used: Refs = Field(default=None, alias="prov:used")
    prov_was_associated_with: Refs = Field(default=None, alias="prov:wasAssociatedWith")
    prov_acted_on_behalf_of: Refs = Field(default=None, alias="prov:actedOnBehalfOf")
    prov_qualified_derivation: Refs = Field(default=None, alias="prov:qualifiedDerivation")
    prov_qualified_association: Refs = Field(default=None, alias="prov:qualifiedAssociation")
    prov_entity: Refs = Field(default=None, alias="prov:entity")
    prov_had_activity: Refs = Field(default=None, alias="prov:hadActivity")
    prov_agent: Refs = Field(default=None, alias="prov:agent")
    prov_had_plan: Refs = Field(default=None, alias="prov:hadPlan")
    prov_had_role: Refs = Field(default=None, alias="prov:hadRole")
    prov_at_location: Refs = Field(default=None, alias="prov:atLocation")
    prov_value: Texts = Field(default=None, alias="prov:value")
    prov_generated_at_time: Times = Field(default=None, alias="prov:generatedAtTime")
    prov_invalidated_at_time: Times = Field(default=None, alias="prov:invalidatedAtTime")
    prov_started_at_time: Times = Field(default=None, alias="prov:startedAtTime")
    prov_ended_at_time: Times = Field(default=None, alias="prov:endedAtTime")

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

    oa_motivated_by: Motivations = Field(default=None, alias="oa:motivatedBy")
    oa_has_target: Refs = Field(default=None, alias="oa:hasTarget")
    oa_has_body: Refs = Field(default=None, alias="oa:hasBody")
    oa_body_value: Texts = Field(default=None, alias="oa:bodyValue")
    oa_has_source: Refs = Field(default=None, alias="oa:hasSource")
    oa_has_selector: Refs = Field(default=None, alias="oa:hasSelector")
    oa_exact: Texts = Field(default=None, alias="oa:exact")
    oa_prefix: Texts = Field(default=None, alias="oa:prefix")
    oa_suffix: Texts = Field(default=None, alias="oa:suffix")
    oa_start: Texts = Field(default=None, alias="oa:start")
    oa_end: Texts = Field(default=None, alias="oa:end")

    adms_status: Refs = Field(default=None, alias="adms:status")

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

    schema_action_status: ActionStatuses = Field(default=None, alias="schema:actionStatus")
    schema_error: Texts = Field(default=None, alias="schema:error")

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

    @model_validator(mode="after")
    def _dataset_types_paired(self) -> Self:
        match self.types:
            case None:
                names = set[str]()
            case str() as one:
                names = {one}
            case list() as many:
                names = set(many)
        pairs = (
            {"dcat:Dataset", "http://www.w3.org/ns/dcat#Dataset"},
            {"schema:Dataset", "https://schema.org/Dataset"},
        )
        hits = [bool(names & pair) for pair in pairs]
        if any(hits) and not all(hits):
            raise ValueError("dcat:Dataset and schema:Dataset come together")
        return self


class Node(Terms):
    node_id: str | None = Field(default=None, alias="@id")


class NamedGraph(Terms):
    node_id: str = Field(alias="@id")
    graph: list[Node] = Field(alias="@graph")


type Context = str | dict[str, JsonValue] | list[str | dict[str, JsonValue]]


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True, serialize_by_alias=True)

    context: Context = Field(alias="@context")
    graph: list[NamedGraph] = Field(alias="@graph")
