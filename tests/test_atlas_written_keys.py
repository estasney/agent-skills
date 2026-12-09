from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.apache.custom import classification_type_name
from agent_skills_mcp.atlas.refs import ClassificationRef, Ref, key_of, parse_key
from tests.atlas_db import locate_project
from tests.conftest import ToolCaller
from tests.test_atlas_concept_names import declare_concept


@pytest.mark.parametrize(
    ("written", "key"),
    [
        pytest.param("rule:FilterCustomersBySalesTerritoryRole", "rule:filtercustomersbysalesterritoryrole", id="rule"),
        pytest.param("rule:chk_SampleVersion_Cardinality", "rule:chk-sampleversion-cardinality", id="constraint"),
        pytest.param("rule:single row", "rule:single-row", id="rule with a blank"),
        pytest.param("system:Shop DB", "system:shop-db", id="system"),
        pytest.param("codebase:Billing_Jobs", "codebase:billing-jobs", id="codebase"),
        pytest.param("glossary:Finance Terms", "glossary:finance-terms", id="glossary"),
        pytest.param("category:Finance Terms/Cash Flow", "category:finance-terms/cash-flow", id="category"),
        pytest.param("classification:PII Data", "classification:pii-data", id="classification"),
        pytest.param("process:system:Shop DB/dbo.LoadOrders", "process:system:shop-db/dbo.LoadOrders", id="process"),
        pytest.param("dataset:Shop DB/ dbo /Orders", "dataset:shop-db/dbo/Orders", id="dataset"),
    ],
)
def test_a_name_that_a_key_holds_whole_is_taken_as_written(written: str, key: str) -> None:
    """
    Arrange: a key whose names are written with capitals, '_', blanks inside or blanks at their ends.
    Act: parse it and print its key.
    Assert: each name that the key holds whole is in its key form, each other name keeps its letters without the
    blanks at its ends, and the key parses to itself.
    """
    printed = key_of(parse_key(written))

    assert printed == key
    assert key_of(parse_key(key)) == key


@pytest.mark.parametrize(
    "key", ["rule:single-row", "system:crm", "category:finance/cash-flow", "process:codebase:etl/jobs/load.py/load"]
)
def test_a_key_in_the_old_form_reads_as_before(key: str) -> None:
    """
    Arrange: a key in the form that stores already hold.
    Act: parse it and print its key.
    Assert: the key is unchanged.
    """
    assert key_of(parse_key(key)) == key


@pytest.mark.parametrize(
    ("key", "written_object"),
    [
        pytest.param("rule:rule:single row", {"kind": "rule", "rule": "rule:single row"}, id="a prefix in the name"),
        pytest.param("rule: ", {"kind": "rule", "rule": " "}, id="a blank name"),
        pytest.param("system:", {"kind": "system", "system": ""}, id="an empty name"),
    ],
)
def test_a_key_and_its_object_are_refused_with_one_message(key: str, written_object: dict[str, object]) -> None:
    """
    Arrange: a reference written as a key, and the same reference written as an object.
    Act: read each as a reference.
    Assert: both are refused; the key's message states the key form in words, then the message of the object.
    """
    with pytest.raises(ValidationError) as as_key:
        TypeAdapter(Ref).validate_python(key)
    with pytest.raises(ValidationError) as as_object:
        TypeAdapter(Ref).validate_python(written_object)

    key_message = str(as_key.value.errors()[0]["msg"])
    object_message = str(as_object.value.errors()[0]["msg"]).removeprefix("Value error, ")

    assert key_message.startswith(f"Value error, must be {key.split(':', maxsplit=1)[0]}:<")
    assert key_message.endswith(object_message)


@pytest.mark.parametrize(
    ("key", "corrected"),
    [
        pytest.param("dataset:crm/100%/orders", "dataset:crm/100%25/orders", id="a percent sign"),
        pytest.param("dataset:crm//orders", "dataset:crm/orders", id="an empty name"),
        pytest.param("field:crm/orders/a%2fb", "field:crm/orders/a%2Fb", id="an escape in lower case"),
    ],
)
def test_a_key_that_cannot_be_read_names_the_corrected_key(key: str, corrected: str) -> None:
    """
    Arrange: a key that breaks the written form in a way that the server can correct.
    Act: read it.
    Assert: the refusal states the form in words and the corrected key, and the corrected key reads.
    """
    with pytest.raises(ValueError, match="the corrected key is") as refused:
        parse_key(key)

    assert str(refused.value).startswith(f"must be {key.split(':', maxsplit=1)[0]}:<")
    assert str(refused.value).endswith(f"the corrected key is {corrected}")
    assert key_of(parse_key(corrected)) == corrected


def declare_rule(call_tool: ToolCaller, project: str, key: str) -> str:
    return declare_concept(
        call_tool, project, {"kind": "rule", "ref": key, "description": "Each sample version has one row."}
    )


def test_a_rule_keeps_its_written_name_and_a_second_written_name_gets_a_note(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a rule declared as 'chk_SampleVersion_Cardinality'.
    Act: declare 'chk SampleVersion Cardinality', which has the same key form, then look the rule up.
    Assert: both are recorded under one key; the first result has no note; the second notes the key and both
    names; the rule shows the name as first written.
    """
    project = locate_project(call_tool, tmp_path)

    first = declare_rule(call_tool, project, "rule:chk_SampleVersion_Cardinality")
    second = declare_rule(call_tool, project, "rule:chk SampleVersion Cardinality")
    about = call_tool("atlas_about", {"key": "rule:chk-sampleversion-cardinality"})

    assert "note:" not in first
    assert (
        "note: rule:chk-sampleversion-cardinality already holds the written name 'chk_SampleVersion_Cardinality'; "
        "this declaration writes 'chk SampleVersion Cardinality'. Both are one rule under the one key."
    ) in second.splitlines()
    assert "named 'chk_SampleVersion_Cardinality'" in about


def test_a_declared_field_declares_its_dataset_and_namespaces(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a declared system.
    Act: declare a field whose dataset and namespace the atlas does not hold, then look up its containers.
    Assert: the declaration is recorded, and the dataset and the namespace are declared on the same evidence.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "system", "ref": "system:wwi"})

    declared = declare_concept(call_tool, project, {"kind": "field", "ref": "field:wwi/Integration/Orders/OrderID"})
    namespace = call_tool("atlas_about", {"key": "namespace:wwi/Integration"})
    dataset = call_tool("atlas_about", {"key": "dataset:wwi/Integration/Orders"})

    assert declared.startswith("Recorded 3 claims.")
    assert "declared namespace:wwi/Integration" in namespace
    assert "declared dataset:wwi/Integration/Orders" in dataset


def test_classifications_written_with_other_characters_get_apart_atlas_type_names() -> None:
    """
    Arrange: classification keys written with a dot, a letter of another script and blanks.
    Act: make the Atlas type name of each.
    Assert: each type name holds only the characters that Atlas permits, and no two are the same.
    """
    keys = ["classification:PII Data", "classification:pii.data", "classification:Größe", "classification:pii-2e-data"]

    names = [classification_type_name(TypeAdapter(ClassificationRef).validate_python(key)) for key in keys]

    assert names == [
        "dataatlas_classification_pii_data",
        "dataatlas_classification_pii.2e.data",
        "dataatlas_classification_gr.f6.sse",
        "dataatlas_classification_pii_2e_data",
    ]
