"""
The Atlas type names that the export writes, and the custom type definitions for each statement that has no
standard Atlas type. Every custom name starts with `dataatlas_`.
"""

from collections.abc import Iterable
from enum import Enum, StrEnum

from agent_skills_mcp.atlas.apache.typedefs import (
    AttributeDef,
    Cardinality,
    ClassificationDef,
    EntityDef,
    EnumDef,
    EnumElementDef,
    RelationshipCategory,
    RelationshipDef,
    RelationshipEndDef,
    TypesDef,
)
from agent_skills_mcp.atlas.refs import ClassificationRef
from agent_skills_mcp.atlas.statements import Cardinality as JoinCardinality
from agent_skills_mcp.atlas.statements import Cause, Missing, RuleStatus, SystemKind, Transformation


class StandardEntity(StrEnum):
    referenceable = "Referenceable"
    asset = "Asset"
    dataset = "DataSet"
    infrastructure = "Infrastructure"
    process = "Process"
    glossary = "AtlasGlossary"
    category = "AtlasGlossaryCategory"
    term = "AtlasGlossaryTerm"
    internal = "__internal"
    """The supertype of the glossary types, which are not referenceable."""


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


class RdbmsEntity(StrEnum):
    """The entity types of the relational model file of the release."""

    instance = "rdbms_instance"
    database = "rdbms_db"
    table = "rdbms_table"
    column = "rdbms_column"
    table_index = "rdbms_index"
    foreign_key = "rdbms_foreign_key"


class RdbmsRelation(StrEnum):
    """The relationship types of the relational model file of the release."""

    instance_databases = "rdbms_instance_databases"
    database_tables = "rdbms_db_tables"
    table_columns = "rdbms_table_columns"
    table_indexes = "rdbms_table_indexes"
    index_columns = "rdbms_index_columns"
    table_foreign_keys = "rdbms_table_foreign_key"
    foreign_key_columns = "rdbms_foreign_key_key_columns"
    foreign_key_table_references = "rdbms_foreign_key_table_references"
    foreign_key_column_references = "rdbms_foreign_key_column_references"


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
    primary_key = "dataatlas_primary_key"
    foreign_key = "dataatlas_foreign_key"
    dataset_index = "dataatlas_index"
    person = "dataatlas_person"
    open_element = "dataatlas_open_element"
    open_field_value = "dataatlas_open_field_value"
    open_relation = "dataatlas_open_relation"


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
    term_relation = "dataatlas_term_relation"
    join_left = "dataatlas_join_left"
    join_right = "dataatlas_join_right"
    formula_term = "dataatlas_formula_term"
    formula_inputs = "dataatlas_formula_inputs"
    rule_scopes = "dataatlas_rule_scopes"
    rule_scope_target = "dataatlas_rule_scope_target"
    gap_subject = "dataatlas_gap_subject"
    gap_glossary_subject = "dataatlas_gap_glossary_subject"
    source_evidence = "dataatlas_source_evidence"
    evidence_supports = "dataatlas_evidence_supports"
    evidence_supports_term = "dataatlas_evidence_supports_term"
    evidence_supports_glossary = "dataatlas_evidence_supports_glossary"
    evidence_supports_category = "dataatlas_evidence_supports_category"
    instance_tables = "dataatlas_instance_tables"
    database_namespaces = "dataatlas_database_namespaces"
    dataset_primary_key = "dataatlas_dataset_primary_key"
    primary_key_fields = "dataatlas_primary_key_fields"
    dataset_foreign_keys = "dataatlas_dataset_foreign_keys"
    foreign_key_fields = "dataatlas_foreign_key_fields"
    foreign_key_references = "dataatlas_foreign_key_references"
    foreign_key_referenced_fields = "dataatlas_foreign_key_referenced_fields"
    dataset_indexes = "dataatlas_dataset_indexes"
    index_fields = "dataatlas_index_fields"
    evidence_speakers = "dataatlas_evidence_speakers"
    open_field_value_element = "dataatlas_open_field_value_element"
    open_field_value_glossary_element = "dataatlas_open_field_value_glossary_element"
    open_relation_subject = "dataatlas_open_relation_subject"
    open_relation_glossary_subject = "dataatlas_open_relation_glossary_subject"
    open_relation_other = "dataatlas_open_relation_other"
    open_relation_glossary_other = "dataatlas_open_relation_glossary_other"
    open_element_home = "dataatlas_open_element_home"
    formula_parameters = "dataatlas_formula_parameters"


class CustomEnum(StrEnum):
    transformation = "dataatlas_transformation"
    cardinality = "dataatlas_cardinality"
    rule_status = "dataatlas_rule_status"
    missing = "dataatlas_missing"
    cause = "dataatlas_cause"
    system_kind = "dataatlas_system_kind"


type TypeName = StandardEntity | CustomEntity | RdbmsEntity
type RelationName = StandardRelation | CustomRelation | RdbmsRelation


def classification_type_name(classification: ClassificationRef) -> str:
    """
    The Atlas type name of a classification: a type name of Atlas starts with a letter and holds letters, digits,
    '_', ' ' and '.'. In the name of the key, each '-' becomes '_', and each character other than an ASCII letter or
    digit becomes '.', its code point in hexadecimal and '.'. The name of a key holds no '_', so two
    classifications never share a type name. The prefix keeps it apart from every other custom type.
    """
    spelled = (
        "_" if char == "-" else char if char.isascii() and char.isalnum() else f".{ord(char):x}."
        for char in classification.classification
    )
    return f"dataatlas_classification_{''.join(spelled)}"


def classification_def(type_name: str, name: str, description: str) -> ClassificationDef:
    """A classification that the export may put on a term or an asset."""
    return ClassificationDef(
        name=type_name,
        description=description,
        entity_types=(StandardEntity.asset, StandardEntity.term),
        options={"name": name},
        service_type="data_atlas",
        type_version="1.0",
    )


def custom_types() -> TypesDef:
    """Every custom enum, entity and relationship type of the export."""

    def enum_of(name: CustomEnum, members: Iterable[Enum]) -> EnumDef:
        elements = tuple(
            EnumElementDef(value=str(member.value), ordinal=ordinal) for ordinal, member in enumerate(members)
        )
        return EnumDef(name=name, element_defs=elements, service_type="data_atlas", type_version="1.0")

    def entity(
        name: CustomEntity, supertype: TypeName, description: str, *attributes: AttributeDef, version: str = "1.0"
    ) -> EntityDef:
        """`version`: the type version, raised at each change of the type."""
        return EntityDef(
            name=name,
            super_types=(supertype,),
            description=description,
            attribute_defs=attributes,
            service_type="data_atlas",
            type_version=version,
        )

    def relation(
        name: CustomRelation,
        category: RelationshipCategory,
        description: str,
        end1: RelationshipEndDef,
        end2: RelationshipEndDef,
        *attributes: AttributeDef,
        version: str = "1.0",
    ) -> RelationshipDef:
        """`version`: the type version, raised at each change of the type."""
        return RelationshipDef(
            name=name,
            relationship_category=category,
            description=description,
            end_def1=end1,
            end_def2=end2,
            attribute_defs=attributes,
            service_type="data_atlas",
            type_version=version,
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
    key_positions = AttributeDef(
        name="positions",
        type_name="array<int>",
        cardinality=Cardinality.list_of,
        description="The place of the field in its list, from 1.",
    )
    return TypesDef(
        enum_defs=(
            enum_of(CustomEnum.transformation, Transformation),
            enum_of(CustomEnum.cardinality, JoinCardinality),
            enum_of(CustomEnum.rule_status, RuleStatus),
            enum_of(CustomEnum.missing, Missing),
            enum_of(CustomEnum.cause, Cause),
            enum_of(CustomEnum.system_kind, SystemKind),
        ),
        entity_defs=(
            entity(
                CustomEntity.system,
                StandardEntity.infrastructure,
                "A deployed data store or application.",
                AttributeDef(
                    name="kind",
                    type_name=CustomEnum.system_kind,
                    is_optional=True,
                    description="A known kind. Another one is the custom attribute kind.",
                ),
                AttributeDef(name="product", type_name="string", is_optional=True),
                version="1.1",
            ),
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
                AttributeDef(name="is_nullable", type_name="boolean", is_optional=True),
                AttributeDef(name="default_value", type_name="string", is_optional=True),
                version="1.1",
            ),
            entity(
                CustomEntity.codebase, StandardEntity.infrastructure, "A repository or service of the organization."
            ),
            entity(
                CustomEntity.person,
                StandardEntity.asset,
                "A person who speaks in a source, such as a transcript, with the name that the source gives.",
                AttributeDef(name="role", type_name="string", is_optional=True),
                AttributeDef(
                    name="authority",
                    type_name="string",
                    is_optional=True,
                    description="authoritative, informed or unknown, as the user stated it.",
                ),
            ),
            entity(
                CustomEntity.derivation,
                StandardEntity.process,
                "A field gets data from another field or from a dataset, as the column lineage of the Hive model.",
                AttributeDef(
                    name="transformation",
                    type_name=CustomEnum.transformation,
                    is_optional=True,
                    description="A known transformation. Another one is the custom attribute transformation.",
                ),
                AttributeDef(name="expression", type_name="string", is_optional=True),
                version="1.1",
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
                "A trace stops at an element of any kind, with the cause.",
                AttributeDef(name="missing", type_name=CustomEnum.missing),
                AttributeDef(
                    name="cause",
                    type_name=CustomEnum.cause,
                    is_optional=True,
                    description="A known cause. Another one is the custom attribute cause.",
                ),
                version="1.2",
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
                AttributeDef(name="evidence_kind", type_name="string", description="passage, report or inference."),
                AttributeDef(name="revision", type_name="string", is_optional=True),
                AttributeDef(name="first_line", type_name="int", is_optional=True),
                AttributeDef(name="last_line", type_name="int", is_optional=True),
                AttributeDef(name="quote", type_name="string", is_optional=True),
                AttributeDef(name="origin", type_name="string", is_optional=True),
                AttributeDef(name="content", type_name="string", is_optional=True),
                AttributeDef(name="method", type_name="string", is_optional=True, description="How it was inferred."),
                AttributeDef(name="reason", type_name="string", is_optional=True, description="Why it was inferred."),
                AttributeDef(
                    name="rests_on",
                    type_name="array<string>",
                    is_optional=True,
                    cardinality=Cardinality.list_of,
                    description="The qualified names of the evidence of the claims that an inference rests on.",
                ),
                AttributeDef(name="producer", type_name="string", description="script, agent or person, by role."),
                AttributeDef(name="recorded", type_name="date"),
                version="1.1",
            ),
            entity(CustomEntity.primary_key, StandardEntity.referenceable, "The fields that identify a record."),
            entity(
                CustomEntity.foreign_key,
                StandardEntity.referenceable,
                "Fields of a dataset that refer to fields of another dataset.",
                AttributeDef(name="constraint_name", type_name="string", is_optional=True),
            ),
            entity(
                CustomEntity.dataset_index,
                StandardEntity.asset,
                "An index on fields of a dataset.",
                AttributeDef(name="is_unique", type_name="boolean"),
            ),
            entity(
                CustomEntity.open_element,
                StandardEntity.asset,
                "An element of a kind that no known type fits.",
                AttributeDef(name="kind", type_name="string", description="The kind name, as written."),
            ),
            entity(
                CustomEntity.open_field_value,
                StandardEntity.referenceable,
                "The value of a field of an element that no known type holds.",
                AttributeDef(name="element_key", type_name="string", description="The key of the element."),
                AttributeDef(name="field_name", type_name="string", description="The field name, as written."),
                AttributeDef(
                    name="value",
                    type_name="string",
                    description="The value, as written. Not indexed.",
                    is_indexable=False,
                ),
            ),
            entity(
                CustomEntity.open_relation,
                StandardEntity.referenceable,
                "An element relates to another, or to itself, by a kind that no known type fits.",
                AttributeDef(name="kind", type_name="string", description="The kind name, as written."),
                AttributeDef(name="subject_key", type_name="string", description="The key of the subject."),
                AttributeDef(name="other_key", type_name="string", description="The key of the other element."),
                AttributeDef(
                    name="description",
                    type_name="string",
                    is_optional=True,
                    description="What the source says of the relation. Not indexed.",
                    is_indexable=False,
                ),
            ),
        ),
        relationship_defs=(
            relation(
                CustomRelation.system_parts,
                RelationshipCategory.aggregation,
                "A system is part of another system.",
                RelationshipEndDef(type_name=StandardEntity.asset, name="parts", cardinality=many, is_container=True),
                RelationshipEndDef(type_name=StandardEntity.asset, name="partOf", cardinality=one),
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
                    type_name=StandardEntity.asset, name="processes", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=StandardEntity.process, name="home", cardinality=one),
            ),
            relation(
                CustomRelation.open_element_home,
                RelationshipCategory.aggregation,
                "A system, namespace, dataset, process or open element holds an open element, such as a routine its "
                "parameter.",
                RelationshipEndDef(
                    type_name=StandardEntity.asset, name="openElements", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.open_element, name="home", cardinality=one),
                version="1.1",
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
                RelationshipEndDef(type_name=StandardEntity.dataset, name="readByProcesses", cardinality=many),
            ),
            relation(
                CustomRelation.process_field_outputs,
                RelationshipCategory.association,
                "A process writes a field.",
                RelationshipEndDef(type_name=StandardEntity.process, name="fieldOutputs", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.dataset, name="writtenByProcesses", cardinality=many),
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
                CustomRelation.term_relation,
                RelationshipCategory.association,
                "A term relates to another term by a kind that no standard glossary relation fits.",
                RelationshipEndDef(type_name=StandardEntity.term, name="relatesTo", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.term, name="relatedFrom", cardinality=many),
                AttributeDef(name="kind", type_name="string", description="The kind of the relation, as written."),
                *glossary_relation_attributes,
            ),
            relation(
                CustomRelation.join_left,
                RelationshipCategory.association,
                "A field of the left side of a join.",
                RelationshipEndDef(type_name=CustomEntity.dataset_join, name="leftFields", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.dataset, name="leftOfJoins", cardinality=many),
                positions,
            ),
            relation(
                CustomRelation.join_right,
                RelationshipCategory.association,
                "A field of the right side of a join.",
                RelationshipEndDef(type_name=CustomEntity.dataset_join, name="rightFields", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.dataset, name="rightOfJoins", cardinality=many),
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
                RelationshipEndDef(type_name=StandardEntity.dataset, name="formulas", cardinality=many),
            ),
            relation(
                CustomRelation.formula_parameters,
                RelationshipCategory.association,
                "A formula reads an open element, such as the parameter of a routine.",
                RelationshipEndDef(type_name=CustomEntity.formula, name="inputParameters", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.open_element, name="formulas", cardinality=many),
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
                "A gap is on an element that is not a glossary type.",
                RelationshipEndDef(type_name=StandardEntity.asset, name="gaps", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.gap, name="subject", cardinality=one),
            ),
            relation(
                CustomRelation.gap_glossary_subject,
                RelationshipCategory.association,
                "A gap is on a glossary, a category or a term.",
                RelationshipEndDef(type_name=StandardEntity.internal, name="gaps", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.gap, name="glossarySubject", cardinality=one),
            ),
            relation(
                CustomRelation.source_evidence,
                RelationshipCategory.association,
                "A passage cites lines of a source.",
                RelationshipEndDef(type_name=CustomEntity.source, name="passages", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.evidence, name="source", cardinality=one),
            ),
            relation(
                CustomRelation.evidence_speakers,
                RelationshipCategory.association,
                "A passage of a transcript holds the words of a person.",
                RelationshipEndDef(type_name=CustomEntity.evidence, name="speakers", cardinality=many),
                RelationshipEndDef(type_name=CustomEntity.person, name="passages", cardinality=many),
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
            relation(
                CustomRelation.instance_tables,
                RelationshipCategory.composition,
                "A relational system holds a table outside any database.",
                RelationshipEndDef(type_name=RdbmsEntity.instance, name="tables", cardinality=many, is_container=True),
                RelationshipEndDef(type_name=RdbmsEntity.table, name="instance", cardinality=one),
            ),
            relation(
                CustomRelation.database_namespaces,
                RelationshipCategory.composition,
                "A database of a relational system holds a namespace, such as a schema.",
                RelationshipEndDef(
                    type_name=RdbmsEntity.database, name="namespaces", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.namespace, name="database", cardinality=one),
            ),
            relation(
                CustomRelation.dataset_primary_key,
                RelationshipCategory.composition,
                "A dataset has a primary key.",
                RelationshipEndDef(
                    type_name=StandardEntity.dataset, name="primaryKey", cardinality=one, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.primary_key, name="dataset", cardinality=one),
            ),
            relation(
                CustomRelation.primary_key_fields,
                RelationshipCategory.association,
                "A field of a primary key.",
                RelationshipEndDef(type_name=CustomEntity.primary_key, name="fields", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.dataset, name="inPrimaryKeys", cardinality=many),
                key_positions,
            ),
            relation(
                CustomRelation.dataset_foreign_keys,
                RelationshipCategory.composition,
                "A dataset holds a foreign key.",
                RelationshipEndDef(
                    type_name=StandardEntity.dataset, name="foreignKeys", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.foreign_key, name="dataset", cardinality=one),
            ),
            relation(
                CustomRelation.foreign_key_fields,
                RelationshipCategory.association,
                "A field of a foreign key.",
                RelationshipEndDef(type_name=CustomEntity.foreign_key, name="fields", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.dataset, name="inForeignKeys", cardinality=many),
                key_positions,
            ),
            relation(
                CustomRelation.foreign_key_references,
                RelationshipCategory.association,
                "A foreign key refers to a dataset.",
                RelationshipEndDef(type_name=CustomEntity.foreign_key, name="referencedDataset", cardinality=one),
                RelationshipEndDef(type_name=StandardEntity.dataset, name="referencedByForeignKeys", cardinality=many),
            ),
            relation(
                CustomRelation.foreign_key_referenced_fields,
                RelationshipCategory.association,
                "A field that a foreign key refers to.",
                RelationshipEndDef(type_name=CustomEntity.foreign_key, name="referencedFields", cardinality=many),
                RelationshipEndDef(
                    type_name=StandardEntity.dataset, name="referencedByForeignKeyFields", cardinality=many
                ),
                key_positions,
            ),
            relation(
                CustomRelation.dataset_indexes,
                RelationshipCategory.composition,
                "A dataset has an index.",
                RelationshipEndDef(
                    type_name=StandardEntity.dataset, name="datasetIndexes", cardinality=many, is_container=True
                ),
                RelationshipEndDef(type_name=CustomEntity.dataset_index, name="dataset", cardinality=one),
            ),
            relation(
                CustomRelation.index_fields,
                RelationshipCategory.association,
                "A field of an index.",
                RelationshipEndDef(type_name=CustomEntity.dataset_index, name="fields", cardinality=many),
                RelationshipEndDef(type_name=StandardEntity.dataset, name="inIndexes", cardinality=many),
                key_positions,
            ),
            *(
                relation(
                    name,
                    RelationshipCategory.association,
                    description,
                    RelationshipEndDef(type_name=statement, name=end, cardinality=one),
                    RelationshipEndDef(type_name=element, name=back, cardinality=many),
                )
                for name, statement, end, element, back, description in (
                    (
                        CustomRelation.open_field_value_element,
                        CustomEntity.open_field_value,
                        "element",
                        StandardEntity.referenceable,
                        "openFieldValues",
                        "An open field value of an entity that is not a glossary type.",
                    ),
                    (
                        CustomRelation.open_field_value_glossary_element,
                        CustomEntity.open_field_value,
                        "glossaryElement",
                        StandardEntity.internal,
                        "openFieldValues",
                        "An open field value of a glossary, a category or a term.",
                    ),
                    (
                        CustomRelation.open_relation_subject,
                        CustomEntity.open_relation,
                        "subject",
                        StandardEntity.referenceable,
                        "openRelations",
                        "The subject of an open relation, an entity that is not a glossary type.",
                    ),
                    (
                        CustomRelation.open_relation_glossary_subject,
                        CustomEntity.open_relation,
                        "glossarySubject",
                        StandardEntity.internal,
                        "openRelations",
                        "The subject of an open relation, a glossary, a category or a term.",
                    ),
                    (
                        CustomRelation.open_relation_other,
                        CustomEntity.open_relation,
                        "other",
                        StandardEntity.referenceable,
                        "openRelatedFrom",
                        "The other element of an open relation, an entity that is not a glossary type.",
                    ),
                    (
                        CustomRelation.open_relation_glossary_other,
                        CustomEntity.open_relation,
                        "glossaryOther",
                        StandardEntity.internal,
                        "openRelatedFrom",
                        "The other element of an open relation, a glossary, a category or a term.",
                    ),
                )
            ),
        ),
    )
