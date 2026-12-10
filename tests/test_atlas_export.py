import io
import json
import random
import zipfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import assert_never
from uuid import UUID

import pytest

from agent_skills_mcp.atlas.apache.archive import archive_bytes
from agent_skills_mcp.atlas.apache.custom import (
    CustomEntity,
    CustomRelation,
    StandardEntity,
    StandardRelation,
    custom_types,
)
from agent_skills_mcp.atlas.apache.gaps import gap_report
from agent_skills_mcp.atlas.apache.instances import (
    Entity,
    EntityWithExtInfo,
    ObjectId,
    Relationship,
)
from agent_skills_mcp.atlas.apache.mapping import (
    AtlasExport,
    Chosen,
    ConflictCause,
    InConflict,
    NotExportedReason,
    StoredClaim,
    StoreSnapshot,
    build_export,
    export_guid,
)
from agent_skills_mcp.atlas.apache.typedefs import (
    AtlasRelease,
    AttributeDef,
    Cardinality,
    EntityDef,
    TypeRegistry,
    TypesDef,
)
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, FailureKind, validate
from agent_skills_mcp.atlas.base import ClaimId, OtherName
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Method,
    Passage,
    Person,
    Reason,
    Rejected,
    Report,
    Script,
    State,
    Upheld,
    stated_by_a_person,
)
from agent_skills_mcp.atlas.precedence import Step
from agent_skills_mcp.atlas.refs import GlossaryRef
from agent_skills_mcp.atlas.sources import (
    DocumentRevision,
    SourceKind,
    SourceKindName,
    SourceOrder,
    SourcePlace,
    StoredDocument,
)
from agent_skills_mcp.atlas.statements import ConceptRelation, ConceptRelationKind
from tests.atlas_db import build_test_project, fill
from tests.atlas_payloads import Payload, category, concept, dataset, field, glossary, parse, process, rule, system
from tests.conftest import ToolCaller


def moment(minutes: int = 0) -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=minutes)


def extractor() -> Agent:
    return Agent(kind="agent", name="atlas-extractor", model="small")


def from_script(payload: Payload, minutes: int = 0) -> Claim:
    return Claim.record(
        parse(payload),
        Report(kind="report", origin="catalog", content="as the script read it"),
        Script(kind="script", name="track"),
        moment(minutes),
    )


def from_user(payload: Payload) -> Claim:
    return Claim.record(
        parse(payload), Report(kind="report", origin="user", content="the user said so"), extractor(), moment()
    )


def read_in(
    payload: Payload, document: str, quote: str = "quoted", minutes: int = 0, revision: str = "0123456789abcdef"
) -> Claim:
    passage = Passage(kind="passage", document=document, revision=revision, first_line=1, last_line=2, quote=quote)
    return Claim.record(parse(payload), passage, extractor(), moment(minutes))


def held(claim: Claim, state: State = State.unverified, verdicts: Sequence[Upheld | Rejected] = ()) -> StoredClaim:
    return StoredClaim(claim=claim, state=state, project="shop-0000", verdicts=tuple(verdicts))


def documents_of(claims: Sequence[StoredClaim]) -> tuple[StoredDocument, ...]:
    """Each cited revision of a document, as a code file."""
    cited = {
        DocumentRevision(stored.claim.evidence.document, stored.claim.evidence.revision)
        for stored in claims
        if isinstance(stored.claim.evidence, Passage)
    }
    return tuple(StoredDocument(cited.document, cited.revision, SourceKind.code) for cited in sorted(cited))


def snapshot_of(
    *claims: StoredClaim,
    documents: Sequence[StoredDocument] | None = None,
    speakers: Mapping[str, str] | None = None,
) -> StoreSnapshot:
    """A snapshot of the claims. `speakers`: the speaker rows, by claim id; none when left out."""
    return StoreSnapshot(
        claims=claims,
        documents=documents_of(claims) if documents is None else tuple(documents),
        default_glossaries={"shop-0000": GlossaryRef.model_validate(glossary("shop-0000"))},
        latest=max((stored.claim.recorded for stored in claims), default=None),
        speakers={} if speakers is None else speakers,
        unrecognized=(),
    )


def exported(
    *claims: StoredClaim,
    documents: Sequence[StoredDocument] | None = None,
    speakers: Mapping[str, str] | None = None,
) -> AtlasExport:
    return build_export(snapshot_of(*claims, documents=documents, speakers=speakers), AtlasRelease())


def registry() -> TypeRegistry:
    return TypeRegistry.of([*AtlasRelease().standard_types(), custom_types()])


def entity(export: AtlasExport, qualified_name: str) -> Entity:
    return next(entity for entity in export.entities if entity.attributes["qualifiedName"] == qualified_name)


def relationships(export: AtlasExport, type_name: str) -> list[Relationship]:
    return [relationship for relationship in export.relationships if relationship.type_name == type_name]


def ends(relationship: Relationship) -> tuple[str, str]:
    return relationship.end1.unique_attributes["qualifiedName"], relationship.end2.unique_attributes["qualifiedName"]


def reasons(export: AtlasExport) -> dict[str, NotExportedReason]:
    return {entry.claim: entry.reason for entry in export.not_exported}


def causes(export: AtlasExport) -> dict[str, ConflictCause]:
    """By claim id, what decided each conflict of the export."""
    return {entry.claim: entry.cause for entry in export.not_exported if isinstance(entry, InConflict)}


def shop() -> list[Claim]:
    """
    Declarations of a small shop: its default glossary, a system with a schema, two tables, their fields, a job,
    three concepts and a rule.
    """
    return [
        from_script({"kind": "glossary", "ref": glossary("shop-0000"), "name": "shop-0000"}),
        from_script({"kind": "system", "ref": system("crm")}),
        from_script(
            {"kind": "namespace", "ref": {"kind": "namespace", "system": "crm", "path": ["public"]}, "level": "schema"}
        ),
        from_script({"kind": "dataset", "ref": dataset("crm", "public", "customer")}),
        from_script({"kind": "dataset", "ref": dataset("crm", "public", "customer_copy")}),
        from_script({"kind": "field", "ref": field("crm", "public", "customer", "id"), "data_type": "int"}),
        from_script({"kind": "field", "ref": field("crm", "public", "customer_copy", "id"), "data_type": "int"}),
        from_script({"kind": "codebase", "ref": {"kind": "codebase", "codebase": "etl"}}),
        from_script({"kind": "process", "ref": process({"kind": "codebase", "codebase": "etl"}, "copy.py", "run")}),
        from_user({"kind": "concept", "ref": concept("customer"), "definition": "A party that buys."}),
        from_user({"kind": "concept", "ref": concept("buyer"), "definition": "One who buys."}),
        from_user({"kind": "concept", "ref": concept("party"), "definition": "A person or organization."}),
        from_script(
            {
                "kind": "rule",
                "ref": rule("live-rows"),
                "description": "Deleted rows stay.",
                "expression": "deleted_at is null",
            }
        ),
    ]


def copy_job() -> Payload:
    return process({"kind": "codebase", "codebase": "etl"}, "copy.py", "run")


def statements() -> list[Claim]:
    """One claim of each statement kind about the shop."""
    customer, copy = dataset("crm", "public", "customer"), dataset("crm", "public", "customer_copy")
    customer_id, copy_id = field("crm", "public", "customer", "id"), field("crm", "public", "customer_copy", "id")
    return [
        read_in({"kind": "name", "subject": customer, "name": "clients"}, "etl/copy.py"),
        read_in({"kind": "description", "subject": customer, "text": "Each customer."}, "etl/copy.py"),
        read_in(
            {
                "kind": "derivation",
                "target": copy,
                "source": customer,
                "transformation": "identity",
                "process": copy_job(),
            },
            "etl/copy.py",
        ),
        read_in(
            {"kind": "derivation", "target": copy_id, "source": customer_id, "transformation": "identity"},
            "etl/copy.py",
        ),
        read_in({"kind": "access", "process": copy_job(), "asset": customer_id, "mode": "read"}, "etl/copy.py"),
        read_in(
            {"kind": "meaning", "asset": customer_id, "concept": concept("customer"), "match": "exact"}, "etl/copy.py"
        ),
        read_in(
            {
                "kind": "concept_relation",
                "subject": concept("buyer"),
                "relation": "synonym",
                "other": concept("customer"),
            },
            "etl/copy.py",
        ),
        read_in(
            {
                "kind": "concept_relation",
                "subject": concept("customer"),
                "relation": "narrower_than",
                "other": concept("party"),
            },
            "etl/copy.py",
        ),
        read_in(
            {
                "kind": "concept_relation",
                "subject": concept("buyer"),
                "relation": "attribute_of",
                "other": concept("party"),
            },
            "etl/copy.py",
        ),
        read_in(
            {"kind": "relationship", "left": [copy_id], "right": [customer_id], "cardinality": "one_to_one"},
            "etl/copy.py",
        ),
        read_in(
            {"kind": "rule_scope", "rule": rule("live-rows"), "scope": customer, "status": "required"}, "etl/copy.py"
        ),
        read_in(
            {"kind": "formula", "concept": concept("customer"), "expression": "count(id)", "inputs": [customer_id]},
            "etl/copy.py",
        ),
        read_in({"kind": "gap", "subject": copy, "missing": "meaning", "cause": "not_parsed"}, "etl/copy.py"),
    ]


def upheld(method: Method, by: Agent | Person | None = None) -> Upheld:
    return Upheld(
        outcome="upheld",
        claim=ClaimId("c-0000000000000000"),
        producer=by or extractor(),
        recorded=moment(),
        method=method,
    )


def rejection(by: Agent | Person | None = None) -> Rejected:
    return Rejected(
        outcome="rejected",
        claim=ClaimId("c-0000000000000000"),
        producer=by or extractor(),
        recorded=moment(),
        reason=Reason.not_stated,
    )


def test_words_of_the_user_count_as_stated_by_a_person() -> None:
    """
    Arrange: a concept that the agent recorded with the user's words, and one it read in a file.
    Act: find whether a person stated each.
    Assert: the user's words count as a person's; the file's do not.
    """
    payload: Payload = {"kind": "concept", "ref": concept("churn"), "definition": "A customer who left."}

    assert (stated_by_a_person(from_user(payload)), stated_by_a_person(read_in(payload, "a.md"))) == (True, False)


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        pytest.param(SourceOrder.structure, ["report", "catalog", "code", "document", "transcript"], id="structure"),
        pytest.param(SourceOrder.meaning, ["report", "document", "transcript", "catalog", "code"], id="meaning"),
    ],
)
def test_each_source_order_puts_a_report_first_and_its_kinds_in_order(order: SourceOrder, expected: list[str]) -> None:
    """
    Arrange: a report and each kind that the source orders name, in reverse order.
    Act: sort them by their place in one source order.
    Assert: the report first, then the kinds in the order for structure or for meaning.
    """
    kinds: list[SourceKindName | None] = [
        *reversed([SourceKind.catalog, SourceKind.code, SourceKind.document, SourceKind.transcript]),
        None,
    ]

    ordered = sorted(kinds, key=lambda kind: SourcePlace.of(kind, order))

    assert [kind or "report" for kind in ordered] == expected


@pytest.mark.parametrize("order", list(SourceOrder))
def test_kinds_that_an_order_does_not_name_come_last_and_are_equal(order: SourceOrder) -> None:
    """
    Arrange: a rendering, a kind that the code does not know, and a transcript.
    Act: compare their places in a source order.
    Assert: the rendering and the unknown kind are equal, and both come after the transcript.
    """
    rendering, wiki, transcript = (
        SourcePlace.of(kind, order) for kind in (SourceKind.rendering, OtherName("wiki"), SourceKind.transcript)
    )

    assert (rendering == wiki, transcript < rendering, transcript < wiki) == (True, True, True)


def test_each_claim_is_exported_or_listed_once_with_its_reason() -> None:
    """
    Arrange: the shop and one claim of each statement kind, a rejected claim, a description of a dataset whose
    system is not declared, and two field declarations with different data types.
    Act: export.
    Assert: each claim is in exactly one of the two lists, with the reason that applies.
    """
    rejected = read_in({"kind": "description", "subject": system("crm"), "text": "Wrong."}, "etl/copy.py")
    orphan_declaration = read_in({"kind": "dataset", "ref": dataset("gone", "orders")}, "etl/copy.py")
    orphan = read_in({"kind": "description", "subject": dataset("gone", "orders"), "text": "Orders."}, "etl/copy.py")
    differing = read_in(
        {"kind": "field", "ref": field("crm", "public", "customer", "id"), "data_type": "text"}, "etl/copy.py"
    )
    claims = [
        *(held(claim) for claim in [*shop(), *statements(), orphan_declaration, orphan, differing]),
        held(rejected, State.rejected, [rejection()]),
    ]

    export = exported(*claims)

    listed = reasons(export)
    assert sorted([*export.exported, *listed]) == sorted(stored.claim.id for stored in claims)
    assert not set(export.exported) & set(listed)
    assert listed == {
        rejected.id: NotExportedReason.rejected,
        orphan_declaration.id: NotExportedReason.container_not_in_force,
        orphan.id: NotExportedReason.container_not_in_force,
        differing.id: NotExportedReason.conflict,
    }


def test_the_export_of_each_statement_kind_passes_validation() -> None:
    """
    Arrange: the shop and one claim of each statement kind.
    Act: export and validate against the standard and custom types.
    Assert: no failure.
    """
    export = exported(*(held(claim) for claim in [*shop(), *statements()]))

    assert validate(export.entities, export.relationships, registry(), CustomAttributeLimits()) == ()


def test_each_statement_kind_maps_to_its_atlas_type() -> None:
    """
    Arrange: the shop and one claim of each statement kind.
    Act: export.
    Assert: each statement has the Atlas type and the ends of its mapping.
    """
    export = exported(*(held(claim) for claim in [*shop(), *statements()]))

    assert entity(export, "dataset:crm/public/customer").type_name == CustomEntity.dataset
    assert entity(export, "concept:customer").type_name == StandardEntity.term
    assert ends(relationships(export, CustomRelation.namespace_datasets)[0]) == (
        "namespace:crm/public",
        "dataset:crm/public/customer",
    )
    copied = "derivation:dataset:crm/public/customer_copy<-dataset:crm/public/customer@process:codebase:etl/copy.py/run"
    field_copied = "derivation:field:crm/public/customer_copy/id<-field:crm/public/customer/id"
    assert {ends(link) for link in relationships(export, StandardRelation.process_inputs)} == {
        (copied, "dataset:crm/public/customer"),
        (field_copied, "field:crm/public/customer/id"),
    }
    assert {ends(link) for link in relationships(export, StandardRelation.process_outputs)} == {
        (copied, "dataset:crm/public/customer_copy"),
        (field_copied, "field:crm/public/customer_copy/id"),
    }
    assert [ends(link) for link in relationships(export, CustomRelation.derivation_process)] == [
        ("process:codebase:etl/copy.py/run", copied)
    ]
    assert entity(export, copied).type_name == CustomEntity.derivation
    assert entity(export, field_copied).custom_attributes["known_process"] == "false"
    assert ends(relationships(export, StandardRelation.is_a)[0]) == ("concept:party", "concept:customer")
    assert ends(relationships(export, StandardRelation.synonym)[0]) == ("concept:buyer", "concept:customer")
    assert ends(relationships(export, CustomRelation.term_attribute)[0]) == ("concept:party", "concept:buyer")
    assert ends(relationships(export, CustomRelation.process_field_inputs)[0]) == (
        "process:codebase:etl/copy.py/run",
        "field:crm/public/customer/id",
    )
    assert {ends(link)[1] for link in relationships(export, StandardRelation.term_anchor)} == {
        "concept:buyer",
        "concept:customer",
        "concept:party",
    }
    assert entity(export, "dataset:crm/public/customer").custom_attributes["names"] == '["clients"]'
    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "Each customer."
    scope = "rule_scope:rule:live-rows@dataset:crm/public/customer"
    assert entity(export, scope).attributes["status"] == "required"
    assert ends(relationships(export, CustomRelation.rule_scopes)[0]) == ("rule:live-rows", scope)
    assert ends(relationships(export, CustomRelation.rule_scope_target)[0]) == ("dataset:crm/public/customer", scope)
    (formula,) = (item for item in export.entities if item.type_name == CustomEntity.formula)
    formula_name = str(formula.attributes["qualifiedName"])
    assert formula.attributes["expression"] == "count(id)"
    assert ends(relationships(export, CustomRelation.formula_term)[0]) == ("concept:customer", formula_name)
    assert ends(relationships(export, CustomRelation.formula_inputs)[0]) == (
        formula_name,
        "field:crm/public/customer/id",
    )
    gap = entity(export, "gap:dataset:crm/public/customer_copy#meaning/not_parsed")
    assert (gap.attributes["missing"], gap.attributes["cause"]) == ("meaning", "not_parsed")
    assert ends(relationships(export, CustomRelation.gap_subject)[0])[0] == "dataset:crm/public/customer_copy"
    (join,) = (item for item in export.entities if item.type_name == CustomEntity.dataset_join)
    assert join.attributes["cardinality"] == "one_to_one"
    assert [(ends(link)[1], link.attributes) for link in relationships(export, CustomRelation.join_left)] == [
        ("field:crm/public/customer_copy/id", {"positions": [1]})
    ]
    assert [(ends(link)[1], link.attributes) for link in relationships(export, CustomRelation.join_right)] == [
        ("field:crm/public/customer/id", {"positions": [1]})
    ]
    source = entity(export, "source:etl/copy.py")
    assert (source.type_name, source.attributes["kind"]) == (CustomEntity.source, "code")
    assert Counter(item.type_name for item in export.entities)[CustomEntity.evidence] == len(export.exported)
    named = statements()[0]
    evidence = entity(export, named.id)
    assert evidence.attributes["quote"] == "quoted"
    assert evidence.attributes["producer"] == "agent atlas-extractor"
    assert (ends(relationships(export, CustomRelation.source_evidence)[0])[0]) == "source:etl/copy.py"
    assert ("dataset:crm/public/customer", named.id) in {
        ends(link) for link in relationships(export, CustomRelation.evidence_supports)
    }


@pytest.mark.parametrize(
    ("state", "verdicts", "status"),
    [
        pytest.param(State.upheld, [upheld(Method.stated)], "ACTIVE", id="upheld"),
        pytest.param(State.unverified, [], "DRAFT", id="unverified"),
        pytest.param(State.stale, [], "OBSOLETE", id="stale"),
    ],
)
def test_a_term_assignment_carries_match_restriction_and_status_and_no_confidence(
    state: State, verdicts: list[Upheld | Rejected], status: str
) -> None:
    """
    Arrange: a narrower meaning with a restriction, in one state.
    Act: export.
    Assert: the assignment's description is the match, its expression the restriction, its status follows the
    state, and it has no confidence.
    """
    meaning = read_in(
        {
            "kind": "meaning",
            "asset": dataset("crm", "public", "customer"),
            "concept": concept("customer"),
            "match": "narrower",
            "restriction": "deleted_at is null",
        },
        "etl/copy.py",
    )

    export = exported(*(held(claim) for claim in shop()), held(meaning, state, verdicts))

    (assignment,) = relationships(export, StandardRelation.semantic_assignment)
    assert assignment.attributes == {
        "createdBy": "agent atlas-extractor",
        "description": "narrower",
        "expression": "deleted_at is null",
        "source": "etl/copy.py@0123456789abcdef#L1-L2",
        "status": status,
    }


@pytest.mark.parametrize(
    ("state", "status"),
    [
        pytest.param(State.upheld, "ACTIVE", id="upheld"),
        pytest.param(State.unverified, "DRAFT", id="unverified"),
        pytest.param(State.contested, "DRAFT", id="contested"),
        pytest.param(State.stale, "OBSOLETE", id="stale"),
    ],
)
def test_the_state_of_a_term_relation_becomes_its_status(state: State, status: str) -> None:
    """
    Arrange: a synonym relation in one state.
    Act: export.
    Assert: its status follows the state, and the entities carry the state of their declarations.
    """
    verdicts = {
        State.upheld: [upheld(Method.stated)],
        State.contested: [upheld(Method.stated), rejection()],
    }.get(state, [])
    relation = read_in(
        {"kind": "concept_relation", "subject": concept("buyer"), "relation": "synonym", "other": concept("customer")},
        "etl/copy.py",
    )

    export = exported(*(held(claim) for claim in shop()), held(relation, state, verdicts))

    (synonym,) = relationships(export, StandardRelation.synonym)
    assert synonym.attributes["status"] == status
    assert entity(export, relation.id).custom_attributes["state"] == state.value
    assert entity(export, "concept:customer").custom_attributes == {"state": "unverified"}


def test_a_report_comes_before_a_passage_of_any_kind() -> None:
    """
    Arrange: a field declared with data type int by a script in a report and with text by an agent in a passage,
    the agent's earlier.
    Act: export.
    Assert: the field has int, and the agent's claim is in conflict with the script's, decided by the source step.
    """
    by_agent = read_in(
        {"kind": "field", "ref": field("crm", "public", "customer", "id"), "data_type": "text"},
        "etl/copy.py",
        minutes=-5,
    )

    export = exported(*(held(claim) for claim in shop()), held(by_agent))

    assert entity(export, "field:crm/public/customer/id").attributes["data_type"] == "int"
    assert reasons(export) == {by_agent.id: NotExportedReason.conflict}
    by_script = from_script({"kind": "field", "ref": field("crm", "public", "customer", "id"), "data_type": "int"})
    assert causes(export) == {by_agent.id: Chosen(by_script.id, Step.source)}


def test_a_claim_that_a_person_stated_comes_before_an_upheld_claim() -> None:
    """
    Arrange: a description of a dataset in the user's words, unverified, and a later description by an agent that
    a verifier upheld.
    Act: export.
    Assert: the user's description is the value; the upheld claim is in conflict, decided by the person step.
    """
    subject = dataset("crm", "public", "customer")
    by_user = from_user({"kind": "description", "subject": subject, "text": "The user's words."})
    upheld_claim = read_in({"kind": "description", "subject": subject, "text": "From code."}, "etl/copy.py", minutes=1)

    export = exported(
        *(held(claim) for claim in shop()), held(by_user), held(upheld_claim, State.upheld, [upheld(Method.reproduced)])
    )

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "The user's words."
    assert causes(export) == {upheld_claim.id: Chosen(by_user.id, Step.person)}


def test_a_claim_that_a_person_upheld_comes_before_a_claim_that_a_verifier_upheld() -> None:
    """
    Arrange: two descriptions of a dataset in one code file, both upheld: the later one by a person, the earlier one
    by a verifier.
    Act: export.
    Assert: the description that the person upheld is the value, decided by the person step.
    """
    subject = dataset("crm", "public", "customer")
    by_verifier = read_in({"kind": "description", "subject": subject, "text": "Earlier."}, "etl/copy.py")
    by_person = read_in({"kind": "description", "subject": subject, "text": "Later."}, "etl/copy.py", minutes=1)

    export = exported(
        *(held(claim) for claim in shop()),
        held(by_verifier, State.upheld, [upheld(Method.reproduced)]),
        held(by_person, State.upheld, [upheld(Method.stated, Person(kind="person", name="ann"))]),
    )

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "Later."
    assert causes(export) == {by_verifier.id: Chosen(by_person.id, Step.person)}


def upheld_by_a_person(claim: Claim, minutes: int) -> Upheld:
    person = Person(kind="person", name="ann")
    return Upheld(outcome="upheld", claim=claim.id, producer=person, recorded=moment(minutes), method=Method.stated)


def test_a_claim_that_a_person_upholds_after_stating_another_value_is_selected() -> None:
    """
    Arrange: the user states a description of a dataset; later the user upholds the description of a source.
    Act: export.
    Assert: the upheld description is the value; the stated one is in conflict, decided by the decision step.
    """
    subject = dataset("crm", "public", "customer")
    by_user = from_user({"kind": "description", "subject": subject, "text": "The user's words."})
    from_code = read_in({"kind": "description", "subject": subject, "text": "From code."}, "etl/copy.py")

    export = exported(
        *(held(claim) for claim in shop()),
        held(by_user),
        held(from_code, State.upheld, [upheld_by_a_person(from_code, 5)]),
    )

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "From code."
    assert causes(export) == {by_user.id: Chosen(from_code.id, Step.decision)}


def test_a_value_that_a_person_states_after_upholding_another_is_selected() -> None:
    """
    Arrange: the user upholds the description of a source; later the user states another description.
    Act: export.
    Assert: the stated description is the value; the upheld one is in conflict, decided by the decision step.
    """
    subject = dataset("crm", "public", "customer")
    from_code = read_in({"kind": "description", "subject": subject, "text": "From code."}, "etl/copy.py")
    by_user = Claim.record(
        parse({"kind": "description", "subject": subject, "text": "The user's words."}),
        Report(kind="report", origin="user", content="the user said so"),
        extractor(),
        moment(5),
    )

    export = exported(
        *(held(claim) for claim in shop()),
        held(from_code, State.upheld, [upheld_by_a_person(from_code, 1)]),
        held(by_user),
    )

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "The user's words."
    assert causes(export) == {from_code.id: Chosen(by_user.id, Step.decision)}


def test_an_upheld_claim_comes_before_an_earlier_unverified_claim() -> None:
    """
    Arrange: two descriptions of a dataset in one code file by agents: an unverified one, and a later one that a
    verifier upheld.
    Act: export.
    Assert: the upheld description is the value; the unverified one is in conflict, decided by the state step.
    """
    subject = dataset("crm", "public", "customer")
    unverified = read_in({"kind": "description", "subject": subject, "text": "Earlier."}, "etl/copy.py")
    upheld_claim = read_in({"kind": "description", "subject": subject, "text": "Later."}, "etl/copy.py", minutes=1)

    export = exported(
        *(held(claim) for claim in shop()), held(unverified), held(upheld_claim, State.upheld, [upheld(Method.implied)])
    )

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "Later."
    assert causes(export) == {unverified.id: Chosen(upheld_claim.id, Step.state)}


def test_the_source_order_of_the_field_decides_between_two_agents() -> None:
    """
    Arrange: two descriptions of one dataset by agents, one in a code file and one in a file of the kind document,
    and two data types of one field, one in a catalog definition and one in the file of the kind document.
    Act: export.
    Assert: the description comes from the document, first in the order for meaning; the data type from the
    catalog, first in the order for structure; each other claim is in conflict, decided by the source step.
    """
    subject = dataset("crm", "public", "customer")
    in_code = read_in({"kind": "description", "subject": subject, "text": "From code."}, "codebase:etl/copy.py")
    in_text = read_in(
        {"kind": "description", "subject": subject, "text": "From the glossary."}, "codebase:etl/glossary.md", minutes=5
    )
    typed = field("crm", "public", "customer", "age")
    in_catalog = read_in(
        {"kind": "field", "ref": typed, "data_type": "smallint"}, "catalog/crm/definitions/v.sql", minutes=5
    )
    in_notes = read_in({"kind": "field", "ref": typed, "data_type": "integer"}, "codebase:etl/glossary.md")
    claims = [*(held(claim) for claim in shop()), *(held(claim) for claim in (in_code, in_text, in_catalog, in_notes))]
    recorded = {"codebase:etl/glossary.md": SourceKind.document, "catalog/crm/definitions/v.sql": SourceKind.catalog}
    documents = [replace(found, kind=recorded.get(found.document, found.kind)) for found in documents_of(claims)]

    export = exported(*claims, documents=documents)

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "From the glossary."
    assert entity(export, "field:crm/public/customer/age").attributes["data_type"] == "smallint"
    assert causes(export) == {
        in_code.id: Chosen(in_text.id, Step.source),
        in_notes.id: Chosen(in_catalog.id, Step.source),
    }


def test_equal_person_state_source_and_authority_give_the_earliest_value() -> None:
    """
    Arrange: two descriptions of one dataset in one code file, the second one later.
    Act: export.
    Assert: the earlier one is the value, decided by the time step.
    """
    subject = dataset("crm", "public", "customer")
    earlier = read_in({"kind": "description", "subject": subject, "text": "Earlier."}, "etl/copy.py", minutes=1)
    later = read_in({"kind": "description", "subject": subject, "text": "Later."}, "etl/copy.py", minutes=2)

    export = exported(*(held(claim) for claim in shop()), held(later), held(earlier))

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "Earlier."
    assert causes(export) == {later.id: Chosen(earlier.id, Step.time)}


def test_a_derivation_without_a_known_process_is_a_derivation_marked_not_known() -> None:
    """
    Arrange: a derivation between two datasets that names no process.
    Act: export.
    Assert: one derivation entity named after the target and the source, marked not known, reads the source and
    writes the target; no plain process stands for it.
    """
    derivation = read_in(
        {
            "kind": "derivation",
            "target": dataset("crm", "public", "customer_copy"),
            "source": dataset("crm", "public", "customer"),
            "transformation": "identity",
        },
        "etl/copy.py",
    )

    export = exported(*(held(claim) for claim in shop()), held(derivation))

    name = "derivation:dataset:crm/public/customer_copy<-dataset:crm/public/customer"
    doer = entity(export, name)
    assert (doer.type_name, doer.custom_attributes["known_process"]) == (CustomEntity.derivation, "false")
    assert doer.attributes["transformation"] == "identity"
    assert [ends(link) for link in relationships(export, StandardRelation.process_inputs)] == [
        (name, "dataset:crm/public/customer")
    ]
    assert [ends(link) for link in relationships(export, StandardRelation.process_outputs)] == [
        (name, "dataset:crm/public/customer_copy")
    ]
    assert relationships(export, CustomRelation.derivation_process) == []


def test_a_derivation_with_its_process_adds_no_input_or_output_to_the_process() -> None:
    """
    Arrange: two derivations with the same ends and process, one by a script as identity and one by an agent as
    an aggregation.
    Act: export.
    Assert: the derivation entity has the script's transformation and is linked to its process; the process has no
    inputs or outputs; the agent's claim is in conflict.
    """
    ends_and_process = {
        "target": dataset("crm", "public", "customer_copy"),
        "source": dataset("crm", "public", "customer"),
        "process": copy_job(),
    }
    by_script = from_script({"kind": "derivation", **ends_and_process, "transformation": "identity"})
    by_agent = read_in({"kind": "derivation", **ends_and_process, "transformation": "aggregation"}, "etl/copy.py")

    export = exported(*(held(claim) for claim in shop()), held(by_script), held(by_agent))

    name = "derivation:dataset:crm/public/customer_copy<-dataset:crm/public/customer@process:codebase:etl/copy.py/run"
    assert entity(export, name).attributes["transformation"] == "identity"
    assert "known_process" not in entity(export, name).custom_attributes
    assert [ends(link) for link in relationships(export, CustomRelation.derivation_process)] == [
        ("process:codebase:etl/copy.py/run", name)
    ]
    assert {ends(link)[0] for link in relationships(export, StandardRelation.process_inputs)} == {name}
    assert {ends(link)[0] for link in relationships(export, StandardRelation.process_outputs)} == {name}
    assert reasons(export) == {by_agent.id: NotExportedReason.conflict}


def test_a_stale_claim_is_exported_and_loses_to_a_claim_in_force() -> None:
    """
    Arrange: a stale description and a description in force of one dataset, and a stale name.
    Act: export.
    Assert: the description in force is the value, the stale description is in conflict, the stale name is exported.
    """
    subject = dataset("crm", "public", "customer")
    stale = read_in({"kind": "description", "subject": subject, "text": "Old."}, "etl/copy.py")
    current = read_in({"kind": "description", "subject": subject, "text": "New."}, "etl/copy.py", minutes=1)
    stale_name = read_in({"kind": "name", "subject": subject, "name": "clients"}, "etl/copy.py")

    export = exported(
        *(held(claim) for claim in shop()), held(stale, State.stale), held(current), held(stale_name, State.stale)
    )

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "New."
    assert reasons(export) == {stale.id: NotExportedReason.conflict}
    assert entity(export, stale_name.id).custom_attributes == {"state": "stale"}


def test_a_claim_upheld_by_a_person_that_became_stale_loses_to_an_unverified_claim_from_the_new_text() -> None:
    """
    Arrange: a description of a dataset that a person upheld and whose text later changed, and an unverified
    description read in the new text.
    Act: export.
    Assert: the unverified description is the value, and the state step decided against the stale one.
    """
    subject = dataset("crm", "public", "customer")
    old = read_in({"kind": "description", "subject": subject, "text": "Old."}, "etl/copy.py")
    new = read_in(
        {"kind": "description", "subject": subject, "text": "New."},
        "etl/copy.py",
        minutes=1,
        revision="fedcba9876543210",
    )

    export = exported(
        *(held(claim) for claim in shop()),
        held(old, State.stale, [upheld(Method.stated, Person(kind="person", name="ann"))]),
        held(new),
    )

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == "New."
    assert causes(export) == {old.id: Chosen(new.id, Step.state)}


def test_identifiers_are_version_5_uuids_of_type_and_names() -> None:
    """
    Arrange: the shop, exported twice, the second time with its claims in another order.
    Act: read the guid of one dataset and of the relationship to one of its fields.
    Assert: each is the fixed version 5 UUID of its type and names, the same in both exports, and another type
    with the same qualified name gets another identifier.
    """
    claims = [held(claim) for claim in shop()]
    shuffled = list(claims)
    random.Random(7).shuffle(shuffled)

    first, second = exported(*claims), exported(*shuffled)

    guid = entity(first, "dataset:crm/public/customer").guid
    (fields_link,) = (
        link
        for link in relationships(first, CustomRelation.dataset_fields)
        if ends(link) == ("dataset:crm/public/customer", "field:crm/public/customer/id")
    )
    assert guid == "2302a4dc-e31b-5ad2-9e3e-2cbf9f25fe7c"
    assert fields_link.guid == "47e16291-8049-5b03-a0d6-83fd2cd1767c"
    assert UUID(guid).version == 5
    assert entity(second, "dataset:crm/public/customer").guid == guid
    assert export_guid(CustomEntity.field, "dataset:crm/public/customer") == "44348f05-77a4-5c1e-aeb4-014fb2e34cea"


def test_two_exports_of_one_store_are_equal_byte_for_byte() -> None:
    """
    Arrange: the shop with one claim of each statement kind, in two orders.
    Act: write both archives.
    Assert: the bytes are equal, the entries are sorted, each has the fixed time, and the export info holds the
    time of the latest record.
    """
    claims = [held(claim) for claim in [*shop(), *statements()]]
    shuffled = list(claims)
    random.Random(11).shuffle(shuffled)

    first = archive_bytes(exported(*claims), registry())
    second = archive_bytes(exported(*shuffled), registry())

    assert first == second
    with zipfile.ZipFile(io.BytesIO(first)) as archive:
        names = archive.namelist()
        assert names == sorted(names)
        assert {info.date_time for info in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}
        info = json.loads(archive.read("atlas-export-info.json"))
    assert info["timeStamp"] == int(moment().timestamp() * 1000)
    assert info["request"]["options"]["atlasRelease"] == "2.5.0"


def test_the_archive_has_the_layout_of_an_atlas_export() -> None:
    """
    Arrange: the shop with one claim of each statement kind.
    Act: write the archive and read it back.
    Assert: the info, order and type definition entries, one entity entry per guid of the order, the custom types,
    and each relationship on the end that comes later in the order.
    """
    export = exported(*(held(claim) for claim in [*shop(), *statements()]))

    with zipfile.ZipFile(io.BytesIO(archive_bytes(export, registry()))) as archive:
        order = json.loads(archive.read("atlas-export-order.json"))
        types = TypesDef.model_validate_json(archive.read("atlas-typesdef.json"))
        stored = {guid: EntityWithExtInfo.model_validate_json(archive.read(f"{guid}.json")).entity for guid in order}
        names = set(archive.namelist())

    assert names == {
        "atlas-export-info.json",
        "atlas-export-order.json",
        "atlas-typesdef.json",
        *(f"{guid}.json" for guid in order),
    }
    assert types == custom_types()
    assert order == [entity.guid for entity in export.entities]
    position = {guid: place for place, guid in enumerate(order)}
    held_relationships = {
        related.relationship_guid: holder
        for holder, entity in stored.items()
        for value in entity.relationship_attributes.values()
        for related in (value if isinstance(value, list) else [value])
    }
    assert set(held_relationships) == {relationship.guid for relationship in export.relationships}
    for relationship in export.relationships:
        later = max(relationship.end1.guid, relationship.end2.guid, key=lambda guid: position[guid])
        assert held_relationships[relationship.guid] == later
    field_entity = next(
        entity for entity in stored.values() if entity.attributes["qualifiedName"] == "field:crm/public/customer/id"
    )
    assert not isinstance(field_entity.relationship_attributes["dataset"], list)


def test_custom_types_name_standard_types_that_the_release_defines() -> None:
    """
    Arrange: the packaged model files of the release and the custom types.
    Act: build one registry of both.
    Assert: every standard name that the export uses is defined, and every custom name starts with the prefix.
    """
    types = registry()

    assert set(StandardEntity) <= set(types.entities)
    assert set(StandardRelation) <= set(types.relationships)
    assert {*CustomEntity, *CustomRelation} <= {*types.entities, *types.relationships}
    assert all(name.startswith("dataatlas_") for name in (*CustomEntity, *CustomRelation))
    assert types.relationships["AtlasGlossarySemanticAssignment"].end_def2.type_name == "Referenceable"


def entity_of(type_name: str, qualified_name: str, **attributes: str) -> Entity:
    return Entity(
        type_name=type_name, guid=f"guid-{qualified_name}", attributes={"qualifiedName": qualified_name, **attributes}
    )


def object_of(entity: Entity) -> ObjectId:
    return ObjectId(
        guid=entity.guid,
        type_name=entity.type_name,
        unique_attributes={"qualifiedName": str(entity.attributes["qualifiedName"])},
    )


def test_validation_names_the_element_and_attribute_of_each_failure() -> None:
    """
    Arrange: entities with a missing required attribute, an unknown attribute, a wrong enum value, a wrong
    primitive value, a repeated qualified name, a repeated identifier and custom attributes past the limits of
    Atlas; relationships with a wrong end, a missing end, an unknown type and two of one type at an end of
    cardinality one.
    Act: validate.
    Assert: one failure of each kind, each naming its element and attribute.
    """
    system_entity = entity_of(CustomEntity.system, "system:crm", name="crm")
    without_name = entity_of(CustomEntity.dataset, "dataset:crm/a")
    with_extra = entity_of(CustomEntity.dataset, "dataset:crm/b", name="b", colour="red")
    wrong_enum = entity_of(CustomEntity.gap, "gap:x", missing="nothing", cause="not_parsed")
    wrong_number = entity_of(CustomEntity.evidence, "c-1", statement="{}", evidence_kind="report", producer="person")
    wrong_number = wrong_number.model_copy(
        update={"attributes": {**wrong_number.attributes, "recorded": 0, "first_line": "one"}}
    )
    twice = entity_of(CustomEntity.system, "system:crm", name="crm").model_copy(update={"guid": "guid-second"})
    same_guid = entity_of(CustomEntity.codebase, "codebase:etl", name="etl").model_copy(update={"guid": "guid-c-1"})
    custom = entity_of(CustomEntity.system, "system:erp", name="erp").model_copy(
        update={"custom_attributes": {"k" * 51: "v", "bad key": "v", "names": "x" * 501}}
    )
    field_entity = entity_of(CustomEntity.field, "field:crm/b/id", name="id")
    gone = entity_of(CustomEntity.field, "field:crm/b/gone", name="gone")
    entities = [
        system_entity,
        without_name,
        with_extra,
        wrong_enum,
        wrong_number,
        twice,
        same_guid,
        custom,
        field_entity,
    ]
    links = [
        Relationship(
            type_name=CustomRelation.dataset_fields,
            guid="r1",
            end1=object_of(system_entity),
            end2=object_of(field_entity),
        ),
        Relationship(
            type_name=CustomRelation.dataset_fields, guid="r2", end1=object_of(with_extra), end2=object_of(field_entity)
        ),
        Relationship(
            type_name=CustomRelation.dataset_fields,
            guid="r3",
            end1=object_of(without_name),
            end2=object_of(field_entity),
        ),
        Relationship(
            type_name=CustomRelation.dataset_fields, guid="r4", end1=object_of(with_extra), end2=object_of(gone)
        ),
        Relationship(
            type_name="dataatlas_unknown", guid="r5", end1=object_of(with_extra), end2=object_of(field_entity)
        ),
    ]

    failures = validate(entities, links, registry(), CustomAttributeLimits())

    found = {(failure.element, failure.attribute, failure.kind) for failure in failures}
    assert found == {
        ("dataset:crm/a", "name", FailureKind.missing_required),
        ("dataset:crm/b", "colour", FailureKind.unknown_attribute),
        ("gap:x", "missing", FailureKind.wrong_value),
        ("c-1", "first_line", FailureKind.wrong_value),
        ("system:crm", "qualifiedName", FailureKind.duplicate_name),
        ("guid-c-1", "guid", FailureKind.duplicate_guid),
        ("system:erp", f"customAttributes.{'k' * 51}", FailureKind.custom_attribute),
        ("system:erp", "customAttributes.bad key", FailureKind.custom_attribute),
        ("system:erp", "customAttributes.names", FailureKind.custom_attribute),
        ("dataatlas_dataset_fields system:crm - field:crm/b/id", "end1", FailureKind.wrong_end),
        ("dataatlas_dataset_fields dataset:crm/b - field:crm/b/gone", "end2", FailureKind.wrong_end),
        ("dataatlas_unknown dataset:crm/b - field:crm/b/id", "typeName", FailureKind.unknown_type),
        ("field:crm/b/id", "dataset", FailureKind.too_many_values),
    }


def test_validation_counts_the_values_of_an_array() -> None:
    """
    Arrange: a type with an array attribute of at most two values, and entities with two and with three values.
    Act: validate.
    Assert: only the entity with three values fails, with too many values.
    """
    tagged = EntityDef(
        name="tagged",
        attribute_defs=(
            AttributeDef(name="qualifiedName", type_name="string"),
            AttributeDef(
                name="tags",
                type_name="array<string>",
                cardinality=Cardinality.set_of,
                is_optional=True,
                values_max_count=2,
            ),
        ),
    )
    types = TypeRegistry.of([TypesDef(entity_defs=(tagged,))])
    two = Entity(type_name="tagged", guid="g2", attributes={"qualifiedName": "two", "tags": ["a", "b"]})
    three = Entity(type_name="tagged", guid="g3", attributes={"qualifiedName": "three", "tags": ["a", "b", "c"]})

    failures = validate([two, three], [], types, CustomAttributeLimits())

    assert [(failure.element, failure.attribute, failure.kind) for failure in failures] == [
        ("three", "tags", FailureKind.too_many_values)
    ]


@pytest.mark.parametrize(
    ("key", "value", "failing"),
    [
        pytest.param("k" * 50, "v" * 500, 0, id="at the limits"),
        pytest.param("k" * 51, "v", 1, id="key of 51"),
        pytest.param("k", "v" * 501, 1, id="value of 501"),
        pytest.param("k", "v" * 498 + "\N{GRINNING FACE}", 0, id="a character outside the basic plane fills 500"),
        pytest.param("k", "v" * 499 + "\N{GRINNING FACE}", 1, id="a character outside the basic plane counts 2"),
    ],
)
def test_custom_attribute_limits_count_utf16_code_units(key: str, value: str, failing: int) -> None:
    """
    Arrange: a custom attribute at or past the limits of Atlas.
    Act: check it.
    Assert: a key of 50 and a value of 500 code units pass; one more fails; a character outside the basic plane
    counts as two units.
    """
    assert len(CustomAttributeLimits().problems(key, value)) == failing


def test_the_gap_report_lists_failures_lacking_fields_unlinked_assets_and_gaps() -> None:
    """
    Arrange: the shop, a meaning of one field, a gap statement in force, a stale gap statement, and a dataset with
    names longer than Atlas allows in a custom attribute.
    Act: export, validate and build the gap report.
    Assert: the custom attribute failure, the lacking recommended fields, the assets and terms without a link, and
    only the gap in force.
    """
    customer_id = field("crm", "public", "customer", "id")
    meaning = read_in(
        {"kind": "meaning", "asset": customer_id, "concept": concept("customer"), "match": "exact"}, "etl/copy.py"
    )
    gap = read_in(
        {
            "kind": "gap",
            "subject": dataset("crm", "public", "customer"),
            "missing": "derivation",
            "cause": "source_unavailable",
        },
        "etl/copy.py",
    )
    stale_gap = read_in(
        {"kind": "gap", "subject": dataset("crm", "public", "customer"), "missing": "access", "cause": "not_parsed"},
        "etl/copy.py",
    )
    names = [
        read_in(
            {"kind": "name", "subject": dataset("crm", "public", "customer_copy"), "name": f"{index}" * 120},
            "etl/copy.py",
        )
        for index in range(5)
    ]
    claims = [*(held(claim) for claim in [*shop(), meaning, gap, *names]), held(stale_gap, State.stale)]
    export = exported(*claims)
    failures = validate(export.entities, export.relationships, registry(), CustomAttributeLimits())

    report = gap_report(export, failures, claims, (), ())

    assert [(failure.element, failure.attribute) for failure in report.failures] == [
        ("dataset:crm/public/customer_copy", "customAttributes.names")
    ]
    assert report.missing_required == ()
    assert {(item.type_name, item.attribute): item.lacking for item in report.lacking}[
        CustomEntity.dataset, "owner"
    ] == 2
    assert report.assets_without_term == (
        "dataset:crm/public/customer",
        "dataset:crm/public/customer_copy",
        "field:crm/public/customer_copy/id",
    )
    assert report.terms_without_asset == ("concept:buyer", "concept:party")
    assert [stored.claim.id for stored in report.gaps] == [gap.id]


def test_equal_steps_up_to_the_time_give_the_value_of_the_smaller_claim_id() -> None:
    """
    Arrange: two descriptions of one dataset in one code file, recorded at the same time.
    Act: export.
    Assert: the value of the claim with the smaller id; the other is in conflict, decided by the claim id step.
    """
    subject = dataset("crm", "public", "customer")
    by_text = {
        text: read_in({"kind": "description", "subject": subject, "text": text}, "etl/copy.py")
        for text in ("One.", "Two.")
    }
    (first_text, first), (_, second) = sorted(by_text.items(), key=lambda item: item[1].id)

    export = exported(*(held(claim) for claim in shop()), held(second), held(first))

    assert entity(export, "dataset:crm/public/customer").attributes["description"] == first_text
    assert causes(export) == {second.id: Chosen(first.id, Step.claim_id)}


def test_an_empty_field_takes_the_value_of_the_next_claim_in_agreement() -> None:
    """
    Arrange: a rule declared by a script without an expression, and by an agent with the same description and an
    expression.
    Act: export.
    Assert: the rule has the script's description and the agent's expression, and both claims are exported.
    """
    fresh = rule("fresh-rows")
    by_script = from_script({"kind": "rule", "ref": fresh, "description": "Rows of today."})
    by_agent = read_in(
        {"kind": "rule", "ref": fresh, "description": "Rows of today.", "expression": "day = today()"}, "etl/copy.py"
    )

    export = exported(*(held(claim) for claim in shop()), held(by_script), held(by_agent))

    declared = entity(export, "rule:fresh-rows")
    assert (declared.attributes["description"], declared.attributes["expression"]) == (
        "Rows of today.",
        "day = today()",
    )
    assert {by_script.id, by_agent.id} <= set(export.exported)
    assert reasons(export) == {}


def test_texts_that_differ_only_in_whitespace_are_the_same_value() -> None:
    """
    Arrange: two descriptions of one dataset that differ only in spaces and line breaks.
    Act: export.
    Assert: no conflict; both claims are exported.
    """
    subject = dataset("crm", "public", "customer")
    one = read_in({"kind": "description", "subject": subject, "text": "Each  customer\nof the shop."}, "etl/copy.py")
    other = read_in({"kind": "description", "subject": subject, "text": "Each customer of the shop."}, "a/b.py")

    export = exported(*(held(claim) for claim in shop()), held(one), held(other))

    assert reasons(export) == {}
    assert {one.id, other.id} <= set(export.exported)


def test_a_rejected_term_relation_and_assignment_are_listed_and_not_in_the_archive() -> None:
    """
    Arrange: a rejected synonym relation and a rejected meaning.
    Act: export and write the archive.
    Assert: neither relationship nor its claim is in the archive; both claims are listed as rejected.
    """
    relation = read_in(
        {"kind": "concept_relation", "subject": concept("buyer"), "relation": "synonym", "other": concept("customer")},
        "etl/copy.py",
    )
    meaning = read_in(
        {
            "kind": "meaning",
            "asset": field("crm", "public", "customer", "id"),
            "concept": concept("customer"),
            "match": "exact",
        },
        "etl/copy.py",
    )

    export = exported(
        *(held(claim) for claim in shop()),
        held(relation, State.rejected, [rejection()]),
        held(meaning, State.rejected, [rejection()]),
    )

    archive = archive_bytes(export, registry())
    assert relationships(export, StandardRelation.synonym) == []
    assert relationships(export, StandardRelation.semantic_assignment) == []
    assert relation.id.encode() not in archive
    assert meaning.id.encode() not in archive
    assert reasons(export) == {relation.id: NotExportedReason.rejected, meaning.id: NotExportedReason.rejected}


def test_the_kind_of_a_source_follows_the_cited_revision() -> None:
    """
    Arrange: one document at two revisions, the first read by a script, the second by an agent; a data type of a
    field cited in each, the script's revision cited by the later claim.
    Act: export.
    Assert: the data type from the revision that a script read, first in the order for structure, wins.
    """
    typed = field("crm", "public", "customer", "age")
    in_rows = read_in({"kind": "field", "ref": typed, "data_type": "smallint"}, "erp/rows", minutes=5, revision="r1")
    in_code = read_in({"kind": "field", "ref": typed, "data_type": "integer"}, "erp/rows", revision="r2")
    documents = [
        StoredDocument("erp/rows", "r1", SourceKind.catalog),
        StoredDocument("erp/rows", "r2", SourceKind.code),
    ]

    export = exported(*(held(claim) for claim in shop()), held(in_rows), held(in_code), documents=documents)

    assert entity(export, "field:crm/public/customer/age").attributes["data_type"] == "smallint"
    assert reasons(export) == {in_code.id: NotExportedReason.conflict}


def test_a_field_at_two_places_of_one_join_side_is_one_relationship() -> None:
    """
    Arrange: a join whose left side names one field twice.
    Act: export and validate.
    Assert: one left relationship with both places, no repeated identifier, and no failure.
    """
    copy_id, customer_id = field("crm", "public", "customer_copy", "id"), field("crm", "public", "customer", "id")
    join = read_in(
        {
            "kind": "relationship",
            "left": [copy_id, copy_id],
            "right": [customer_id, customer_id],
            "cardinality": "one_to_one",
        },
        "etl/copy.py",
    )

    export = exported(*(held(claim) for claim in shop()), held(join))

    assert [link.attributes for link in relationships(export, CustomRelation.join_left)] == [{"positions": [1, 2]}]
    guids = [*(item.guid for item in export.entities), *(link.guid for link in export.relationships)]
    assert len(guids) == len(set(guids))
    assert validate(export.entities, export.relationships, registry(), CustomAttributeLimits()) == ()


def test_each_end_of_each_relationship_is_an_entity_of_the_export() -> None:
    """
    Arrange: the shop and one claim of each statement kind.
    Act: export.
    Assert: both ends of every relationship are entities of the export, with the type that the end names.
    """
    export = exported(*(held(claim) for claim in [*shop(), *statements()]))

    types = {item.guid: item.type_name for item in export.entities}
    assert all(
        types.get(end.guid) == end.type_name
        for relationship in export.relationships
        for end in (relationship.end1, relationship.end2)
    )


def glossary_statements() -> list[Claim]:
    """A sales glossary with a category tree, the customer term moved into it, and the new term fields."""
    return [
        from_user({"kind": "glossary", "ref": glossary("sales"), "name": "Sales"}),
        from_user({"kind": "description", "subject": glossary("sales"), "text": "Words of the sales team."}),
        from_user({"kind": "category", "ref": category("sales", "party"), "name": "Party"}),
        read_in(
            {
                "kind": "category",
                "ref": category("sales", "buyer"),
                "name": "Buyer",
                "parent": category("sales", "party"),
            },
            "etl/glossary.md",
        ),
        from_user({"kind": "concept_glossary", "concept": concept("customer"), "glossary": glossary("sales")}),
        read_in(
            {"kind": "concept_category", "concept": concept("customer"), "category": category("sales", "buyer")},
            "etl/glossary.md",
        ),
        read_in({"kind": "abbreviation", "concept": concept("customer"), "text": "CUST"}, "etl/glossary.md"),
        read_in({"kind": "usage", "concept": concept("customer"), "text": "Count once."}, "etl/glossary.md"),
    ]


def test_the_export_of_each_glossary_statement_kind_and_relation_kind_passes_validation() -> None:
    """
    Arrange: the shop, one claim of each statement kind, the glossary statements and one claim of each relation kind
    but `same_as`, which merges.
    Act: export and validate against the standard and custom types.
    Assert: no failure, and each claim is exported.
    """
    relations = [
        read_in(
            {
                "kind": "concept_relation",
                "subject": concept("buyer"),
                "relation": kind.value,
                "other": concept("party"),
            },
            "etl/glossary.md",
        )
        for kind in ConceptRelationKind
        if kind is not ConceptRelationKind.same_as
    ]
    claims = [*shop(), *statements(), *glossary_statements(), *relations]
    export = exported(*(held(claim) for claim in claims))

    assert validate(export.entities, export.relationships, registry(), CustomAttributeLimits()) == ()
    assert export.not_exported == ()


def test_glossaries_and_categories_map_to_glossary_entities_with_their_links() -> None:
    """
    Arrange: the shop and the glossary statements.
    Act: export.
    Assert: the glossary with its short description, each category anchored to it, the child category linked to its
    parent, the term anchored to the glossary of its glossary statement, and the term in its category.
    """
    export = exported(*(held(claim) for claim in [*shop(), *glossary_statements()]))

    sales = entity(export, "glossary:sales")
    assert (sales.type_name, sales.attributes["name"], sales.attributes["shortDescription"]) == (
        StandardEntity.glossary,
        "Sales",
        "Words of the sales team.",
    )
    assert entity(export, "category:sales/buyer").type_name == StandardEntity.category
    assert entity(export, "category:sales/buyer").attributes["name"] == "Buyer"
    assert sorted(ends(link) for link in relationships(export, StandardRelation.category_anchor)) == [
        ("glossary:sales", "category:sales/buyer"),
        ("glossary:sales", "category:sales/party"),
    ]
    assert [ends(link) for link in relationships(export, StandardRelation.category_hierarchy)] == [
        ("category:sales/party", "category:sales/buyer")
    ]
    (categorized,) = relationships(export, StandardRelation.term_categorization)
    assert ends(categorized) == ("category:sales/buyer", "concept:customer")
    assert categorized.attributes == {"description": "quoted", "status": "DRAFT"}
    assert {ends(link) for link in relationships(export, StandardRelation.term_anchor)} == {
        ("glossary:sales", "concept:customer"),
        ("glossary:shop-0000", "concept:buyer"),
        ("glossary:shop-0000", "concept:party"),
    }
    customer = entity(export, "concept:customer")
    assert (customer.attributes["abbreviation"], customer.attributes["usage"]) == ("CUST", "Count once.")
    assert sales.custom_attributes == {"state": "unverified"}


def test_glossaries_and_categories_come_before_terms_in_the_entity_order() -> None:
    """
    Arrange: the shop and the glossary statements.
    Act: export.
    Assert: the glossaries come first, then the categories, then the terms.
    """
    export = exported(*(held(claim) for claim in [*shop(), *glossary_statements()]))

    order = [
        entity.type_name
        for entity in export.entities
        if entity.type_name in {StandardEntity.glossary, StandardEntity.category, StandardEntity.term}
    ]
    assert order == [
        StandardEntity.glossary,
        StandardEntity.glossary,
        StandardEntity.category,
        StandardEntity.category,
        StandardEntity.term,
        StandardEntity.term,
        StandardEntity.term,
    ]
    assert [entity.type_name for entity in export.entities[: len(order)]] == order


class Ends(StrEnum):
    """Which concept of a relation is end 1 of its relationship."""

    sorted = "sorted"
    subject = "subject"
    other = "other"


@pytest.mark.parametrize(
    ("kind", "type_name", "first"),
    [
        pytest.param(ConceptRelationKind.related, StandardRelation.related_term, Ends.sorted),
        pytest.param(ConceptRelationKind.synonym, StandardRelation.synonym, Ends.sorted),
        pytest.param(ConceptRelationKind.antonym, StandardRelation.antonym, Ends.sorted),
        pytest.param(ConceptRelationKind.preferred_term, StandardRelation.preferred_term, Ends.other),
        pytest.param(ConceptRelationKind.replacement, StandardRelation.replacement_term, Ends.other),
        pytest.param(ConceptRelationKind.translation, StandardRelation.translation, Ends.subject),
        pytest.param(ConceptRelationKind.parent_concept, StandardRelation.is_a, Ends.other),
        pytest.param(ConceptRelationKind.valid_value, StandardRelation.valid_value, Ends.subject),
        pytest.param(ConceptRelationKind.attribute, CustomRelation.term_attribute, Ends.other),
    ],
)
@pytest.mark.parametrize(
    ("subject", "other"),
    [
        pytest.param("buyer", "party", id="subject-sorts-first"),
        pytest.param("party", "buyer", id="subject-sorts-last"),
    ],
)
def test_each_relation_kind_maps_to_its_relationship_type_with_its_ends(
    kind: ConceptRelationKind, type_name: str, first: Ends, subject: str, other: str
) -> None:
    """
    Arrange: the shop and one relation of the kind, once with a subject that sorts before the other concept and once
    with one that sorts after it.
    Act: export.
    Assert: one relationship of the type. A symmetric kind has its ends in key order in both cases; a directed kind
    has the end that its direction names as end 1, so its ends swap with the subject.
    """
    relation = read_in(
        {"kind": "concept_relation", "subject": concept(subject), "relation": kind.value, "other": concept(other)},
        "etl/glossary.md",
    )
    match first:
        case Ends.sorted:
            expected = ("concept:buyer", "concept:party")
        case Ends.subject:
            expected = (f"concept:{subject}", f"concept:{other}")
        case Ends.other:
            expected = (f"concept:{other}", f"concept:{subject}")
        case _:
            assert_never(first)

    export = exported(*(held(claim) for claim in [*shop(), relation]))

    assert [ends(link) for link in relationships(export, type_name)] == [expected]


def test_the_stored_values_of_the_earlier_relation_kinds_still_parse() -> None:
    """
    Arrange: the stored values of the related, parent concept and attribute kinds of an earlier store.
    Act: parse a relation with each.
    Assert: each parses to its kind.
    """
    kinds = [
        parse({"kind": "concept_relation", "subject": concept("buyer"), "relation": value, "other": concept("party")})
        for value in ("related_to", "narrower_than", "attribute_of")
    ]

    assert [statement.relation for statement in kinds if isinstance(statement, ConceptRelation)] == [
        ConceptRelationKind.related,
        ConceptRelationKind.parent_concept,
        ConceptRelationKind.attribute,
    ]


def test_a_category_of_another_glossary_than_the_term_is_a_conflict() -> None:
    """
    Arrange: the shop with a sales glossary and its category, and concept:buyer, which no statement moves out of
    the default glossary, in that category.
    Act: export.
    Assert: the categorization is not exported, with the reason conflict.
    """
    misfiled = read_in(
        {"kind": "concept_category", "concept": concept("buyer"), "category": category("sales", "party")},
        "etl/glossary.md",
    )
    export = exported(*(held(claim) for claim in [*shop(), *glossary_statements()[:3], misfiled]))

    assert reasons(export)[misfiled.id] is NotExportedReason.conflict
    assert relationships(export, StandardRelation.term_categorization) == []


@pytest.mark.parametrize("field_kind", ["abbreviation", "usage"])
def test_a_term_field_takes_the_single_value_choice_and_the_other_value_conflicts(field_kind: str) -> None:
    """
    Arrange: two values of the field of one term: one that the user reported, one read in a code file.
    Act: export.
    Assert: the report gives the value, and the other claim is not exported, with the reason conflict.
    """
    reported = from_user({"kind": field_kind, "concept": concept("customer"), "text": "From the user."})
    read = read_in({"kind": field_kind, "concept": concept("customer"), "text": "From the code."}, "etl/copy.py")

    export = exported(*(held(claim) for claim in [*shop(), reported, read]))

    assert entity(export, "concept:customer").attributes[field_kind] == "From the user."
    assert reasons(export) == {read.id: NotExportedReason.conflict}


def test_two_glossary_statements_of_one_term_take_the_single_value_choice() -> None:
    """
    Arrange: two glossaries, and two glossary statements of one term: the user's and one read in a document.
    Act: export.
    Assert: the term is anchored to the glossary of the user's statement only, and the other is a conflict.
    """
    glossaries = [
        from_user({"kind": "glossary", "ref": glossary("sales"), "name": "Sales"}),
        from_user({"kind": "glossary", "ref": glossary("finance"), "name": "Finance"}),
    ]
    reported = from_user({"kind": "concept_glossary", "concept": concept("customer"), "glossary": glossary("sales")})
    read = read_in(
        {"kind": "concept_glossary", "concept": concept("customer"), "glossary": glossary("finance")},
        "etl/glossary.md",
    )

    export = exported(*(held(claim) for claim in [*shop(), *glossaries, reported, read]))

    anchored = [ends(link) for link in relationships(export, StandardRelation.term_anchor)]
    assert ("glossary:sales", "concept:customer") in anchored
    assert ("glossary:finance", "concept:customer") not in anchored
    assert reasons(export) == {read.id: NotExportedReason.conflict}


def test_a_category_without_its_glossary_is_not_exported() -> None:
    """
    Arrange: a category of a glossary that no claim declares.
    Act: export.
    Assert: the category is listed with the reason container not in force.
    """
    orphan = from_user({"kind": "category", "ref": category("sales", "party"), "name": "Party"})

    export = exported(*(held(claim) for claim in [*shop(), orphan]))

    assert reasons(export) == {orphan.id: NotExportedReason.container_not_in_force}


def test_the_gap_report_counts_terms_without_abbreviation_or_usage_and_glossaries_without_description() -> None:
    """
    Arrange: the shop and the glossary statements: one of three terms has an abbreviation and a usage, and one of
    two glossaries has a description.
    Act: export, validate and build the gap report.
    Assert: two terms lack each field, and one glossary lacks its short description. Categories lack nothing.
    """
    claims = [held(claim) for claim in [*shop(), *glossary_statements()]]
    export = exported(*claims)
    failures = validate(export.entities, export.relationships, registry(), CustomAttributeLimits())

    lacking = {
        (item.type_name, item.attribute): item.lacking for item in gap_report(export, failures, claims, (), ()).lacking
    }

    assert lacking[StandardEntity.term, "abbreviation"] == 2
    assert lacking[StandardEntity.term, "usage"] == 2
    assert lacking[StandardEntity.glossary, "shortDescription"] == 1
    assert not any(type_name == StandardEntity.category for type_name, _ in lacking)


def anchor_counts(export: AtlasExport, type_name: str, anchor: str) -> dict[str, int]:
    """For each entity of the type, the number of anchors that end on it."""
    counts = {
        name: 0
        for item in export.entities
        if item.type_name == type_name and isinstance(name := item.attributes["qualifiedName"], str)
    }
    for link in relationships(export, anchor):
        counts[ends(link)[1]] += 1
    return counts


def test_a_term_keeps_the_default_glossary_when_its_declaration_claim_is_rejected() -> None:
    """
    Arrange: the shop, whose default glossary declaration is rejected.
    Act: export.
    Assert: the default glossary is still an entity, named by the project id, without a state, and each
    term has exactly one anchor, to it.
    """
    claims = [held(claim) for claim in shop()]
    claims[0] = held(shop()[0], State.rejected, [rejection(Person(kind="person", name="ann"))])

    export = exported(*claims)

    default = entity(export, "glossary:shop-0000")
    assert default.attributes["name"] == "shop-0000"
    assert default.custom_attributes == {}
    assert anchor_counts(export, StandardEntity.term, StandardRelation.term_anchor) == {
        "concept:buyer": 1,
        "concept:customer": 1,
        "concept:party": 1,
    }
    assert {ends(link)[0] for link in relationships(export, StandardRelation.term_anchor)} == {"glossary:shop-0000"}


def test_the_default_glossary_needs_no_claim() -> None:
    """
    Arrange: the shop without the declaration of its default glossary.
    Act: export.
    Assert: the default glossary is an entity named by the project id, and each term is anchored to it.
    """
    export = exported(*(held(claim) for claim in shop()[1:]))

    assert entity(export, "glossary:shop-0000").attributes["name"] == "shop-0000"
    assert anchor_counts(export, StandardEntity.term, StandardRelation.term_anchor) == {
        "concept:buyer": 1,
        "concept:customer": 1,
        "concept:party": 1,
    }


def test_each_term_and_each_category_has_exactly_one_anchor() -> None:
    """
    Arrange: the shop, one claim of each statement kind, the glossary statements and one claim of each relation kind
    but `same_as`, which merges.
    Act: export.
    Assert: each term and each category has exactly one anchor.
    """
    relations = [
        read_in(
            {
                "kind": "concept_relation",
                "subject": concept("buyer"),
                "relation": kind.value,
                "other": concept("party"),
            },
            "etl/glossary.md",
        )
        for kind in ConceptRelationKind
        if kind is not ConceptRelationKind.same_as
    ]
    export = exported(*(held(claim) for claim in [*shop(), *statements(), *glossary_statements(), *relations]))

    terms = anchor_counts(export, StandardEntity.term, StandardRelation.term_anchor)
    categories = anchor_counts(export, StandardEntity.category, StandardRelation.category_anchor)
    assert set(terms.values()) == {1}
    assert set(categories.values()) == {1}
    assert len(terms) == 3
    assert len(categories) == 2


def test_a_glossary_statement_that_names_a_glossary_not_in_the_export_leaves_the_default_glossary() -> None:
    """
    Arrange: the shop, and a glossary statement of a term that names a glossary that no claim declares.
    Act: export.
    Assert: the statement is listed with the reason container not in force, and the term is anchored to the default
    glossary.
    """
    stray = from_user({"kind": "concept_glossary", "concept": concept("customer"), "glossary": glossary("sales")})

    export = exported(*(held(claim) for claim in [*shop(), stray]))

    assert reasons(export) == {stray.id: NotExportedReason.container_not_in_force}
    assert ("glossary:shop-0000", "concept:customer") in [
        ends(link) for link in relationships(export, StandardRelation.term_anchor)
    ]


def test_categories_that_are_parents_of_each_other_are_not_exported() -> None:
    """
    Arrange: a glossary with two categories, each declared with the other as its parent, and a term in one of them.
    Act: export.
    Assert: no hierarchy link is written, both declarations are listed with the reason conflict, and the term's
    category statement is listed with the reason container not in force.
    """
    sales = from_user({"kind": "glossary", "ref": glossary("sales"), "name": "Sales"})
    party = from_user(
        {"kind": "category", "ref": category("sales", "party"), "name": "Party", "parent": category("sales", "buyer")}
    )
    buyer = from_user(
        {"kind": "category", "ref": category("sales", "buyer"), "name": "Buyer", "parent": category("sales", "party")}
    )
    moved = from_user({"kind": "concept_glossary", "concept": concept("customer"), "glossary": glossary("sales")})
    filed = from_user(
        {"kind": "concept_category", "concept": concept("customer"), "category": category("sales", "buyer")}
    )

    export = exported(*(held(claim) for claim in [*shop(), sales, party, buyer, moved, filed]))

    assert relationships(export, StandardRelation.category_hierarchy) == []
    assert reasons(export) == {
        party.id: NotExportedReason.conflict,
        buyer.id: NotExportedReason.conflict,
        filed.id: NotExportedReason.container_not_in_force,
    }
    assert validate(export.entities, export.relationships, registry(), CustomAttributeLimits()) == ()


def said_by_user(payload: Payload, minutes: int) -> Claim:
    """A statement of the user, recorded at the minute."""
    return Claim.record(
        parse(payload), Report(kind="report", origin="user", content="the user said so"), extractor(), moment(minutes)
    )


def test_the_latest_role_and_authority_in_force_of_a_person_are_exported() -> None:
    """
    Arrange: a person, an earlier role and authority and a later role and authority, all stated by the user and in
    force.
    Act: export.
    Assert: the person entity has the later role and authority, and the earlier claims are not exported.
    """
    person = said_by_user({"kind": "person", "ref": "person:ann", "name": "Ann"}, 0)
    earlier = [
        said_by_user({"kind": "person_role", "subject": "person:ann", "role": "Analyst"}, 1),
        said_by_user({"kind": "authority", "subject": "person:ann", "authority": "authoritative"}, 1),
    ]
    later = [
        said_by_user({"kind": "person_role", "subject": "person:ann", "role": "Data engineer"}, 2),
        said_by_user({"kind": "authority", "subject": "person:ann", "authority": "informed"}, 2),
    ]

    export = exported(*(held(claim) for claim in (*shop(), person, *earlier, *later)))

    assert entity(export, "person:ann").attributes["role"] == "Data engineer"
    assert entity(export, "person:ann").attributes["authority"] == "informed"
    assert reasons(export) == {claim.id: NotExportedReason.conflict for claim in earlier}


def test_an_export_without_a_path_writes_the_archive_beside_the_store(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store with the shop.
    Act: export without a path, twice.
    Assert: the result names the archive in the folder of the store, named after the project, and both exports
    write the same bytes.
    """
    project = build_test_project().id
    fill(data_dir, shop())
    archive = data_dir / f"{project}-atlas-export.zip"

    written = call_tool("atlas_export", {"project": project})
    first = archive.read_bytes()
    call_tool("atlas_export", {"project": project})

    assert written.startswith(f"wrote {archive}:")
    assert archive.read_bytes() == first
