from pathlib import Path

import pytest
from sqlalchemy import Connection, update

from agent_skills_mcp.atlas import index, orm
from agent_skills_mcp.atlas.base import StoredRecord
from agent_skills_mcp.atlas.claims import Claim, Found, Report, Script, UnrecognizedClaim, stored_claim
from agent_skills_mcp.atlas.queries.writes import build_claim_insert, build_thing_insert
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    DatasetDeclaration,
    FieldDeclaration,
    NamespaceDeclaration,
    SystemDeclaration,
)
from tests.atlas_db import Atlases, build_test_project
from tests.test_atlas_index import recorded

CONTAINERS = Script(kind="script", name="containers")


def stored(
    connection: Connection,
    statements: list[SystemDeclaration | NamespaceDeclaration | DatasetDeclaration | FieldDeclaration],
) -> None:
    """Store each statement as a reported claim in force with its thing row, as the index holds a declaration."""
    for statement in statements:
        claim = Claim.record(
            statement,
            Report(kind="report", origin="the data team", content="stated in a meeting"),
            Script(kind="script", name="test"),
            recorded(),
        )
        connection.execute(build_claim_insert(build_test_project().id, claim))
        connection.execute(build_thing_insert(claim.id, statement))
    connection.execute(update(orm.Claim).values(state="unverified"))


def wide_dataset(fields: int) -> list[SystemDeclaration | NamespaceDeclaration | DatasetDeclaration | FieldDeclaration]:
    """The dataset big/s/t with `fields` fields, and neither its namespace nor its system."""
    context = StoredRecord()
    return [
        DatasetDeclaration.model_validate({"kind": "dataset", "ref": "dataset:big/s/t"}, context=context),
        *(
            FieldDeclaration.model_validate({"kind": "field", "ref": f"field:big/s/t/f{number}"}, context=context)
            for number in range(fields)
        ),
    ]


def parsed_records(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The id of each claim record that the index parses from now on."""
    parsed: list[str] = []

    def counting(claim_id: str, kind: str, record: str, state: str | None) -> Found | UnrecognizedClaim:
        parsed.append(claim_id)
        return stored_claim(claim_id, kind, record, state)

    monkeypatch.setattr(index, "stored_claim", counting)
    return parsed


def test_missing_containers_of_a_store_of_many_elements_read_only_the_witness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Arrange: a store of more than 40000 elements: one dataset and its fields, with no namespace and no system.
    Act: find the missing containers.
    Assert: the namespace and the system are missing, each with the dataset as witness, the element with the
    smallest key; the index parses the record of that witness alone, once for each container.
    """
    with Atlases() as atlases, atlases.open_with_project(tmp_path).writer.begin() as connection:
        statements = wide_dataset(40_001)
        stored(connection, statements)
        parsed = parsed_records(monkeypatch)

        missing = index.missing_containers(connection, build_test_project().id, CONTAINERS)

    assert [(key_of(container), witness.statement) for container, witness in missing] == [
        ("namespace:big/s", statements[0]),
        ("system:big", statements[0]),
    ]
    assert len(parsed) == 2


def test_a_store_without_a_missing_container_parses_no_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: a store of more than 40000 elements whose system and namespace are declared.
    Act: find the missing containers.
    Assert: none is missing, and the index parses no claim record.
    """
    context = StoredRecord()
    with Atlases() as atlases, atlases.open_with_project(tmp_path).writer.begin() as connection:
        stored(
            connection,
            [
                SystemDeclaration.model_validate({"kind": "system", "ref": "system:big"}, context=context),
                NamespaceDeclaration.model_validate({"kind": "namespace", "ref": "namespace:big/s"}, context=context),
                *wide_dataset(40_001),
            ],
        )
        parsed = parsed_records(monkeypatch)

        missing = index.missing_containers(connection, build_test_project().id, CONTAINERS)

    assert missing == []
    assert parsed == []
