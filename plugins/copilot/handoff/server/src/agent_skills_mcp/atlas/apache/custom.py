"""
The Atlas type names that the export writes, and the custom type definitions for each statement that has no
standard Atlas type. Every custom name starts with `dataatlas_`.
"""

from collections.abc import Iterable
from enum import Enum, StrEnum

from agent_skills_mcp.atlas.apache.typedefs import (
    AttributeDef,
    Cardinality,
    EntityDef,
    EnumDef,
    EnumElementDef,
    RelationshipCategory,
    RelationshipDef,
    RelationshipEndDef,
    TypesDef,
)
from agent_skills_mcp.atlas.statements import Cardinality as JoinCardinality
from agent_skills_mcp.atlas.statements import Cause, Missing, RuleStatus, Transformation


class StandardEntity(StrEnum):
    referenceable = "Referenceable"
    asset = "Asset"
    dataset = "DataSet"
    infrastructure = "Infrastructure"
    process = "Process"
    glossary = "AtlasGlossary"
    category = "AtlasGlossaryCategory"
    term = "AtlasGlossaryTerm"


class StandardRelation(StrEnum):
    process_inputs = "dataset_process_inputs"
    process_outputs = "process_dataset_outputs"
    term_anchor = "AtlasGlossaryTermAnchor"
    category_anchor = "AtlasGlossaryCategoryAnchor"
    category_hierarchy = "AtlasGlossaryCategoryHierarchyLink"
    term_categorization = "AtlasGlossaryTermCategorization"
    semantic_assignment = "AtlasGlossarySemanticAssignment"
    related_term = "AtlasGlossaryRelatedTerm"
    synonym = "AtlasGlossarySynonym"
    antonym = "AtlasGlossaryAntonym"
    preferred_term = "AtlasGlossaryPreferredTerm"
    replacement_term = "AtlasGlossaryReplacementTerm"
    translation = "AtlasGlossaryTranslation"
    is_a = "AtlasGlossaryIsARelationship"
    valid_value = "AtlasGlossaryValidValue"


class StandardEnum(StrEnum):
    term_relationship_status = "AtlasGlossaryTermRelationshipStatus"


class CustomEntity(StrEnum):
    system = "dataatlas_system"
    namespace = "dataatlas_namespace"
    dataset = "dataatlas_dataset"
    field = "dataatlas_field"
    codebase = "dataatlas_codebase"
    derivation = "dataatlas_derivation"
    dataset_join = "dataatlas_join"
    formula = "dataatlas_formula"
    rule = "dataatlas_rule"
    rule_scope = "dataatlas_rule_scope"
    gap = "dataatlas_gap"
    source = "dataatlas_source"
    evidence = "dataatlas_evidence"


class CustomRelation(StrEnum):
    system_parts = "dataatlas_system_parts"
    system_namespaces = "dataatlas_system_namespaces"
    namespace_namespaces = "dataatlas_namespace_namespaces"
    system_datasets = "dataatlas_system_datasets"
    namespace_datasets = "dataatlas_namespace_datasets"
    dataset_fields = "dataatlas_dataset_fields"
    process_home = "dataatlas_process_home"
    derivation_process = "dataatlas_derivation_process"
    process_field_inputs = "dataatlas_process_field_inputs"
    process_field_outputs = "dataatlas_process_field_outputs"
    term_attribute = "dataatlas_term_attribute"
    join_left = "dataatlas_join_left"
    join_right = "dataatlas_join_right"
    formula_term = "dataatlas_formula_term"
    formula_inputs = "dataatlas_formula_inputs"
    rule_scopes = "dataatlas_rule_scopes"
    rule_scope_target = "dataatlas_rule_scope_target"
    gap_subject = "dataatlas_gap_subject"
    source_evidence = "dataatlas_source_evidence"
    evidence_supports = "dataatlas_evidence_supports"
    evidence_supports_term = "dataatlas_evidence_supports_term"
    evidence_supports_glossary = "dataatlas_evidence_supports_glossary"
    evidence_supports_category = "dataatlas_evidence_supports_category"


class CustomEnum(StrEnum):
    transformation = "dataatlas_transformation"
    cardinality = "dataatlas_cardinality"
    rule_status = "dataatlas_rule_status"
    missing = "dataatlas_missing"
    cause = "dataatlas_cause"


type TypeName = StandardEntity | CustomEntity


def custom_types() -> TypesDef:
    """Every custom enum, entity and relationship type of the export."""

    def enum_of(name: CustomEnum, members: Iterable[Enum]) -> EnumDef:
        elements = tuple(
            EnumElementDef(value=str(member.value), ordinal=ordinal) for ordinal, member in enumerate(members)
        )
        return EnumDef(name=name, element_defs=elements, service_type="data_atlas", type_version="1.0")

    def entity(name: CustomEntity, supertype: TypeName, description: str, *attributes: AttributeDef) -> EntityDef:
        return EntityDef(
            name=name,
            super_types=(supertype,),
            description=description,
            attribute_defs=attributes,
            service_type="data_atlas",
            type_version="1.0",
        )

    def relation(
        name: CustomRelation,
        category: RelationshipCategory,
        description: str,
        end1: RelationshipEndDef,
        end2: RelationshipEndDef,
        *attributes: AttributeDef,
    ) -> RelationshipDef:
        return RelationshipDef(
            name=name,
            relationship_category=category,
            description=description,
            end_def1=end1,
            end_def2=end2,
            attribute_defs=attributes,
            service_type="data_atlas",
            type_version="1.0",
        )

    many = Cardinality.set_of
    one = Cardinality.single
    glossary_relation_attributes = (
        AttributeDef(name="description", type_name="string", is_optional=True),
        AttributeDef(name="expression", type_name="string", is_optional=True),
        AttributeDef(name="status", type_name=StandardEnum.term_relationship_status, is_optional=True),
        AttributeDef(name="steward", type_name="string", is_optional=True),
        AttributeDef(name="source", type_name="string", is_optional=True),
    )
    positions = AttributeDef(
        name="positions",
        type_name="array<int>",
        cardinality=Cardinality.list_of,
        description="The places of the field in its side, from 1, in ascending order.",
    )
    return TypesDef(
        enum_defs=(
            enum_of(CustomEnum.transformation, Transformation),
            enum_of(CustomEnum.cardinality, JoinCardinality),
            enum_of(CustomEnum.rule_status, RuleStatus),
            enum_of(CustomEnum.missing, Missing),
            enum_of(CustomEnum.cause, Cause),
        ),
        entity_defs=(
            entity(CustomEntity.system, StandardEntity.infrastructure, "A deployed data store or application."),
            entity(
                CustomEntity.namespace,
                StandardEntity.infrastructure,
                "A level between a system and a dataset, such as a database or a schema.",
                AttributeDef(name="level", type_name="string", is_optional=True),
            ),
            entity(CustomEntity.dataset, StandardEntity.dataset, "A collection of records that share fields."),
            entity(
                CustomEntity.field,
                StandardEntity.dataset,
                "One named value in the records of a dataset.",
                AttributeDef(name="data_type", type_name="string", is_optional=True),
            ),
            entity(
                CustomEntity.codebase, StandardEntity.infrastructure, "A repository or service of the organization."
            ),
            entity(
                CustomEntity.derivation,
                StandardEntity.process,
                "A field gets data from another field or from a dataset, as the column lineage of the Hive model.",
                AttributeDef(name="transformation", type_name=CustomEnum.transformation),
                AttributeDef(name="expression", type_name="string", is_optional=True),
            ),
            entity(
                CustomEntity.dataset_join,
                StandardEntity.referenceable,
                "Records of two datasets match on paired fields.",
                AttributeDef(name="cardinality", type_name=CustomEnum.cardinality),
            ),
            entity(
                CustomEntity.formula,
                StandardEntity.referenceable,
                "A term computed by an expression over fields.",
                AttributeDef(name="expression", type_name="string"),
            ),
            entity(
                CustomEntity.rule,
                StandardEntity.asset,
                "A condition on data.",
                AttributeDef(name="expression", type_name="string", is_optional=True),
            ),
            entity(
                CustomEntity.rule_scope,
                StandardEntity.referenceable,
                "A rule applies to a system, namespace, dataset or field.",
                AttributeDef(name="status", type_name=CustomEnum.rule_status),
                AttributeDef(name="having_field", type_name="string", is_optional=True),
            ),
            entity(
                CustomEntity.gap,
                StandardEntity.referenceable,
                "A trace stops at a dataset, field or process, with the cause.",
                AttributeDef(name="missing", type_name=CustomEnum.missing),
                AttributeDef(name="cause", type_name=CustomEnum.cause),
            ),
            entity(
                CustomEntity.source,
                StandardEntity.asset,
                "A document that the atlas read.",
                AttributeDef(name="kind", type_name="string"),
            ),
            entity(
                CustomEntity.evidence,
                StandardEntity.referenceable,
                "One claim of the atlas: its statement and the support for it.",
                AttributeDef(name="statement", type_name="string", description="The statement as JSON."),
                AttributeDef(name="evidence_kind", type_name="string", description="passage or report."),
                AttributeDef(name="revision", type_name="string", is_optional=True),
                AttributeDef(name="first_line", type_name="int", is_optional=True),
                AttributeDef(name="last_line", type_name="int", is_optional=True),
                AttributeDef(name="quote", type_name="string", is_optional=True),
                AttributeDef(name="origin", type_name="string", is_optional=True),
                AttributeDef(name="content", type_name="string", is_optional=True),
                AttributeDef(name="producer", type_name="string", description="script, agent or person, by role."),
                AttributeDef(name="recorded", type_name="date"),
            ),
        ),
        relationship_defs=(
            relation(
                CustomRelation.system_parts,
                RelationshipCategory.aggregation,
                "A system is part of another system.",
                RelationshipEndDef(type_name=CustomEntity.system, name="parts", cardinality=many, is_container=True),
                RelationshipEndDef(type_name=CustomEntity.system, name="partOf", cardinality=one),
            ),
            relation(
                CustomRelation.system_namespaces,
                RelationshipCategory.composition,
                "A system holds a namespace.",
                RelationshipEndDef(
                    type_name=CustomEntity.system, name="namespaces", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.namespace, name="system", cardinality=one),
            ),
            relation(
                CustomRelation.namespace_namespaces,
                RelationshipCategory.composition,
                "A namespace holds a namespace.",
                RelationshipEndDef(
                    type_name=CustomEntity.namespace, name="namespaces", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.namespace, name="parent", cardinality=one),
            ),
            relation(
                CustomRelation.system_datasets,
                RelationshipCategory.composition,
                "A system holds a dataset outside any declared namespace.",
                RelationshipEndDef(type_name=CustomEntity.system, name="datasets", cardinality=many, is_container=True),
                RelationshipEndDef(type_name=CustomEntity.dataset, name="system", cardinality=one),
            ),
            relation(
                CustomRelation.namespace_datasets,
                RelationshipCategory.composition,
                "The deepest declared namespace of a dataset's path holds the dataset.",
                RelationshipEndDef(
                    type_name=CustomEntity.namespace, name="datasets", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.dataset, name="namespace", cardinality=one),
            ),
            relation(
                CustomRelation.dataset_fields,
                RelationshipCategory.composition,
                "A dataset holds a field.",
                RelationshipEndDef(type_name=CustomEntity.dataset, name="fields", cardinality=many, is_container=True),
                RelationshipEndDef(type_name=CustomEntity.field, name="dataset", cardinality=one),
            ),
            relation(
                CustomRelation.process_home,
                RelationshipCategory.aggregation,
                "A process runs in a system or belongs to a codebase.",
                RelationshipEndDef(
                    type_name=StandardEntity.infrastructure, name="processes", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=StandardEntity.process, name="home", cardinality=one),
            ),
            relation(
                CustomRelation.derivation_process,
                RelationshipCategory.aggregation,
                "A process does a field derivation.",
                RelationshipEndDef(
                    type_name=StandardEntity.process, name="fieldDerivations", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.derivation, name="process", cardinality=one),
            ),
            relation(
                CustomRelation.process_field_inputs,
                RelationshipCategory.association,
                "A process reads a field.",
                RelationshipEndDef(type_name=StandardEntity.process, name="fieldInputs", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.field, name="readByProcesses", cardinality=many),
            ),
            relation(
                CustomRelation.process_field_outputs,
                RelationshipCategory.association,
                "A process writes a field.",
                RelationshipEndDef(type_name=StandardEntity.process, name="fieldOutputs", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.field, name="writtenByProcesses", cardinality=many),
            ),
            relation(
                CustomRelation.term_attribute,
                RelationshipCategory.association,
                "A term is an attribute of another term.",
                RelationshipEndDef(type_name=StandardEntity.term, name="attributes", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.term, name="attributeOf", cardinality=many),
                *glossary_relation_attributes,
            ),
            relation(
                CustomRelation.join_left,
                RelationshipCategory.association,
                "A field of the left side of a join.",
                RelationshipEndDef(type_name=CustomEntity.dataset_join, name="leftFields", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.field, name="leftOfJoins", cardinality=many),
                positions,
            ),
            relation(
                CustomRelation.join_right,
                RelationshipCategory.association,
                "A field of the right side of a join.",
                RelationshipEndDef(type_name=CustomEntity.dataset_join, name="rightFields", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.field, name="rightOfJoins", cardinality=many),
                positions,
            ),
            relation(
                CustomRelation.formula_term,
                RelationshipCategory.association,
                "A formula computes a term.",
                RelationshipEndDef(type_name=StandardEntity.term, name="formulas", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.formula, name="term", cardinality=one),
            ),
            relation(
                CustomRelation.formula_inputs,
                RelationshipCategory.association,
                "A formula reads a field.",
                RelationshipEndDef(type_name=CustomEntity.formula, name="inputFields", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.field, name="formulas", cardinality=many),
            ),
            relation(
                CustomRelation.rule_scopes,
                RelationshipCategory.composition,
                "A rule has a scope.",
                RelationshipEndDef(type_name=CustomEntity.rule, name="scopes", cardinality=many, is_container=True),
                RelationshipEndDef(type_name=CustomEntity.rule_scope, name="rule", cardinality=one),
            ),
            relation(
                CustomRelation.rule_scope_target,
                RelationshipCategory.association,
                "A rule scope applies to a system, namespace, dataset or field.",
                RelationshipEndDef(type_name=StandardEntity.asset, name="ruleScopes", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.rule_scope, name="target", cardinality=one),
            ),
            relation(
                CustomRelation.gap_subject,
                RelationshipCategory.association,
                "A gap is on a dataset, field or process.",
                RelationshipEndDef(type_name=StandardEntity.asset, name="gaps", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.gap, name="subject", cardinality=one),
            ),
            relation(
                CustomRelation.source_evidence,
                RelationshipCategory.association,
                "A passage cites lines of a source.",
                RelationshipEndDef(type_name=CustomEntity.source, name="passages", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.evidence, name="source", cardinality=one),
            ),
            relation(
                CustomRelation.evidence_supports,
                RelationshipCategory.association,
                "A claim supports an entity.",
                RelationshipEndDef(type_name=StandardEntity.referenceable, name="evidence", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.evidence, name="supports", cardinality=many),
            ),
            relation(
                CustomRelation.evidence_supports_term,
                RelationshipCategory.association,
                "A claim supports a glossary term.",
                RelationshipEndDef(type_name=StandardEntity.term, name="evidence", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.evidence, name="supportsTerms", cardinality=many),
            ),
            relation(
                CustomRelation.evidence_supports_glossary,
                RelationshipCategory.association,
                "A claim supports a glossary.",
                RelationshipEndDef(type_name=StandardEntity.glossary, name="evidence", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.evidence, name="supportsGlossaries", cardinality=many),
            ),
            relation(
                CustomRelation.evidence_supports_category,
                RelationshipCategory.association,
                "A claim supports a glossary category.",
                RelationshipEndDef(type_name=StandardEntity.category, name="evidence", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.evidence, name="supportsCategories", cardinality=many),
            ),
        ),
    )
