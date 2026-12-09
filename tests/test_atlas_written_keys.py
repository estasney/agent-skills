import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.apache.custom import classification_type_name
from agent_skills_mcp.atlas.refs import ClassificationRef, Ref, key_of, parse_key
from tests.atlas_db import locate_project
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal
from tests.test_atlas_concept_names import declare_concept
from tests.test_atlas_open_lists import exported_entities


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
    assert f": {written_object['kind']} {object_message}" in key_message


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


def test_a_note_on_a_second_written_name_needs_two_names_that_somebody_wrote(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a system declared by its key form, and a concept declared as 'Maße'.
    Act: declare the system as 'WideWorldImporters'; then, in one call, declare 'Masse' twice with two definitions.
    Assert: the system gets no note, since nobody wrote another name; the concept gets one note for the pair.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "system", "ref": "system:wideworldimporters"})
    declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:Maße", "definition": "Dimensions."})

    system = declare_concept(call_tool, project, {"kind": "system", "ref": "system:WideWorldImporters"})
    concept = call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": [
                {"kind": "concept", "ref": "concept:Masse", "definition": "Mass."},
                {"kind": "concept", "ref": "concept:Masse", "definition": "Weight."},
            ],
            "origin": "user",
            "content": "Masse is mass.",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert "note:" not in system
    assert [line for line in concept.splitlines() if line.startswith("note:")] == [
        "note: concept:masse already holds the written name 'Maße'; this declaration writes 'Masse'. Both are one "
        "concept under the one key."
    ]


def test_the_export_names_a_system_a_codebase_and_a_rule_as_written(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a system, a codebase and a rule, each declared by a name that differs from its key form.
    Act: export the atlas.
    Assert: each entity has the written name as its name, and its key as its qualified name.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "system", "ref": "system:Sales DB"})
    declare_concept(call_tool, project, {"kind": "codebase", "ref": "codebase:Billing_Jobs"})
    declare_rule(call_tool, project, "rule:CK_Orders_Amount")

    entities = exported_entities(call_tool, tmp_path / "atlas.zip").values()
    names = {
        entity.attributes.get("qualifiedName"): entity.attributes.get("name")
        for entity in entities
        if str(entity.attributes.get("qualifiedName", "")).startswith(("system:", "codebase:", "rule:"))
    }

    assert names == {
        "system:sales-db": "Sales DB",
        "codebase:billing-jobs": "Billing_Jobs",
        "rule:ck-orders-amount": "CK_Orders_Amount",
    }


def import_rows_of(call_tool: ToolCaller, project: str, path: Path, system: str) -> str:
    path.write_text(
        json.dumps({"kind": "dataset", "system": system, "path": ["dbo", "Orders"]}) + "\n", encoding="utf-8"
    )
    return call_tool("atlas_import_catalog", {"project": project, "rows_file": str(path)})


def test_a_tracked_source_takes_its_name_as_written(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas.
    Act: track the source 'Sales.DB' and import a rows file that names it as written.
    Assert: the key is the key form of the written name, the written name is kept, and the import is accepted.
    """
    project = locate_project(call_tool, tmp_path)

    tracked = call_tool("atlas_track_source", {"project": project, "name": "Sales.DB"})
    imported = import_rows_of(call_tool, project, tmp_path / "rows.jsonl", "Sales.DB")
    about = call_tool("atlas_about", {"key": "system:sales.db"})

    assert tracked.startswith("Tracked system:sales.db")
    assert imported.startswith("Imported 1 new claims")
    assert "named 'Sales.DB'" in about


def test_a_name_whose_earlier_key_is_declared_takes_that_key(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas that declares system:sales-db, the key that an earlier version made of 'Sales.DB'.
    Act: track 'Sales.DB', import a rows file that names it, and declare a dataset of 'Sales.DB'.
    Assert: each takes system:sales-db, and no system:sales.db is declared.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "system", "ref": "system:sales-db"})

    tracked = call_tool("atlas_track_source", {"project": project, "name": "Sales.DB"})
    imported = import_rows_of(call_tool, project, tmp_path / "rows.jsonl", "Sales.DB")
    declared = declare_concept(call_tool, project, {"kind": "dataset", "ref": "dataset:Sales.DB/dbo/Customers"})
    systems = call_tool(
        "atlas_query", {"sql": "select key from thing where kind = :kind", "parameters": {"kind": "system"}}
    )
    datasets = call_tool(
        "atlas_query", {"sql": "select key from thing where kind = :kind", "parameters": {"kind": "dataset"}}
    )

    assert tracked.startswith("Tracked system:sales-db")
    assert imported.startswith("Imported 1 new claims")
    assert declared == "Recorded 1 claims."
    assert "system:sales.db" not in systems
    assert "dataset:sales-db/dbo/Orders" in datasets
    assert "dataset:sales-db/dbo/Customers" in datasets


@pytest.mark.parametrize(
    ("key", "problem"),
    [
        pytest.param("rule:---", "write a name with a letter or a digit", id="a name that folds to nothing"),
        pytest.param("rule:___", "write a name with a letter or a digit", id="underscores alone"),
        pytest.param("rule:a/b", "write '/' inside the name as '%2F'; the corrected key is rule:a%2Fb", id="a rule"),
        pytest.param("system:a/b", "the corrected key is system:a%2Fb", id="a system"),
        pytest.param("glossary:a/b", "the corrected key is glossary:a%2Fb", id="a glossary"),
        pytest.param("dataset:wwi", "it needs 2 names or more", id="a dataset without a name"),
        pytest.param("SYSTEM:wwi", "the kind is written in lower case; the corrected key is system:wwi", id="a kind"),
        pytest.param(
            "process:System:wwi/x",
            "the kind of its home is written in lower case; the corrected key is process:system:wwi/x",
            id="the kind of a home",
        ),
        pytest.param("process:system:wwi", "it needs a name after its home", id="a process without a name"),
        pytest.param(
            "dataset:system:wwi/Sales/Orders",
            "the corrected key is dataset:wwi/Sales/Orders",
            id="a key inside a key",
        ),
    ],
)
def test_a_refused_key_states_the_form_in_words_and_the_corrected_key(key: str, problem: str) -> None:
    """
    Arrange: a key that a worker wrote in a form that the server cannot read.
    Act: read it.
    Assert: the refusal states the key form, says what breaks it in words, gives the corrected key where the
    server can make one, and holds no message of the parsing library.
    """
    with pytest.raises(ValueError) as refused:
        parse_key(key)

    assert str(refused.value).startswith("must be ")
    assert problem in str(refused.value)
    assert "should have" not in str(refused.value)


def test_a_kind_word_before_a_colon_is_a_part_of_the_name(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas.
    Act: declare rule:Dataset:Amount, then the rules rule:Dataset:Amount/2024 and rule:rule:Amount, which do not
    read.
    Assert: the first is the rule named 'Dataset:Amount'; the corrected key of the second keeps 'Dataset:', and
    that of the third drops only the prefix of its own kind.
    """
    project = locate_project(call_tool, tmp_path)

    declared = declare_rule(call_tool, project, "rule:Dataset:Amount")
    about = call_tool("atlas_about", {"key": "rule:Dataset:Amount"})
    slashed = refusal(call_tool, "atlas_declare", rule_declaration(project, "rule:Dataset:Amount/2024"))
    prefixed = refusal(call_tool, "atlas_declare", rule_declaration(project, "rule:rule:Amount"))

    assert declared == "Recorded 1 claims."
    assert "named 'Dataset:Amount'" in about
    assert "the corrected key is rule:Dataset:Amount%2F2024" in slashed
    assert "without the prefix 'rule:'; the corrected key is rule:Amount" in prefixed


def rule_declaration(project: str, key: str) -> dict[str, object]:
    return {
        "project": project,
        "statements": [{"kind": "rule", "ref": key, "description": "Each amount is positive."}],
        "origin": "user",
        "content": "Each amount is positive.",
        "agent": "claude",
        "model": "opus",
    }


def test_two_written_names_of_one_key_in_one_call_get_a_note(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas.
    Act: declare the rules 'CK Orders' and 'ck_orders', which have one key, in one call.
    Assert: the result notes the key and both names.
    """
    project = locate_project(call_tool, tmp_path)
    declaration = rule_declaration(project, "rule:CK Orders")
    declaration["statements"] = [
        {"kind": "rule", "ref": "rule:CK Orders", "description": "Each amount is positive."},
        {"kind": "rule", "ref": "rule:ck_orders", "description": "Each amount is positive."},
    ]

    declared = call_tool("atlas_declare", declaration)

    assert (
        "note: rule:ck-orders already holds the written name 'CK Orders'; this declaration writes 'ck_orders'. "
        "Both are one rule under the one key."
    ) in declared.splitlines()


def test_a_system_that_is_part_of_itself_is_refused_in_words(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas that declares system:sales-db, the key that an earlier version made of 'Sales.DB'.
    Act: track 'Sales.DB' as part of 'sales db', and declare system:Sales.DB as part of system:Sales DB.
    Assert: both are refused in words, without a message of the parsing library.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "system", "ref": "system:sales-db"})

    tracked = refusal(call_tool, "atlas_track_source", {"project": project, "name": "Sales.DB", "part_of": "sales db"})
    declaration = rule_declaration(project, "rule:x")
    declaration["statements"] = [{"kind": "system", "ref": "system:Sales.DB", "part_of": "system:Sales DB"}]
    declared = refusal(call_tool, "atlas_declare", declaration)

    assert "a system cannot be part of itself" in tracked
    assert "a system cannot be part of itself" in declared
    assert all("Value error" not in text and "errors.pydantic.dev" not in text for text in (tracked, declared))
