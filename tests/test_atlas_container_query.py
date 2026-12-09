import time
from collections.abc import Sequence
from pathlib import Path

import pytest
from sqlalchemy import Connection, insert, update

from agent_skills_mcp.atlas import index, orm
from agent_skills_mcp.atlas.base import ClaimId, StoredRecord
from agent_skills_mcp.atlas.claims import Claim, Report, Script
from agent_skills_mcp.atlas.queries.writes import utc_text
from agent_skills_mcp.atlas.refs import container_of, key_of, name_of, path_containers
from agent_skills_mcp.atlas.statements import (
    DatasetDeclaration,
    FieldDeclaration,
    NamespaceDeclaration,
    ProcessDeclaration,
    SystemDeclaration,
    declaration_kind,
)
from tests.atlas_db import Atlases, build_test_project
from tests.test_atlas_index import recorded

CONTAINERS = Script(kind="script", name="containers")

type Element = SystemDeclaration | NamespaceDeclaration | DatasetDeclaration | FieldDeclaration | ProcessDeclaration


def declared(statements: Sequence[Element]) -> list[Claim]:
    """Each statement as a claim that a report states."""
    report = Report(kind="report", origin="the data team", content="stated in a meeting")
    producer = Script(kind="script", name="test")
    moment = recorded()
    return [Claim.record(statement, report, producer, moment) for statement in statements]


def stored(connection: Connection, claims: Sequence[Claim]) -> None:
    """
    Store the claims in force with their thing rows, as the index holds a declaration. The rows go in with one bulk
    insert for each table.
    """
    project = build_test_project().id
    connection.execute(
        insert(orm.Claim),
        [
            {
                "id": claim.id,
                "project": project,
                "kind": claim.statement.kind,
                "state": "unverified",
                "producer_kind": claim.producer.kind,
                "producer_name": claim.producer.name,
                "evidence_kind": claim.evidence.kind,
                "document": None,
                "revision": None,
                "first_line": None,
                "last_line": None,
                "recorded": utc_text(claim.recorded),
                "record": claim.model_dump_json(),
            }
            for claim in claims
        ],
    )
    things: list[dict[str, str | None]] = []
    for claim in claims:
        match claim.statement:
            case (
                SystemDeclaration(ref=ref)
                | NamespaceDeclaration(ref=ref)
                | DatasetDeclaration(ref=ref)
                | FieldDeclaration(ref=ref)
                | ProcessDeclaration(ref=ref)
            ):
                container = container_of(ref)
                things.append(
                    {
                        "key": key_of(ref),
                        "kind": declaration_kind(ref),
                        "container": None if container is None else key_of(container),
                        "name": name_of(ref),
                        "claim": claim.id,
                    }
                )
            case statement:
                raise TypeError(f"expected the declaration of an element, got {statement.kind}")
    connection.execute(insert(orm.Thing), things)


def parsed(text: str) -> Element:
    """The declaration of the element whose key is `text`."""
    kind = text.split(":", 1)[0]
    payload = {"kind": kind, "ref": text}
    context = StoredRecord()
    match kind:
        case "system":
            return SystemDeclaration.model_validate(payload, context=context)
        case "namespace":
            return NamespaceDeclaration.model_validate(payload, context=context)
        case "dataset":
            return DatasetDeclaration.model_validate(payload, context=context)
        case "field":
            return FieldDeclaration.model_validate(payload, context=context)
        case "process":
            return ProcessDeclaration.model_validate(payload, context=context)
        case _:
            raise ValueError(f"no element kind in {text}")


@pytest.fixture(scope="module")
def wide_dataset() -> list[Claim]:
    """The dataset big/s/t and 40000 fields of it, each declared, without its namespace and its system."""
    return declared([parsed("dataset:big/s/t"), *(parsed(f"field:big/s/t/f{number}") for number in range(40_000))])


def test_missing_containers_of_a_store_of_many_elements_read_only_the_witness(
    tmp_path: Path, wide_dataset: list[Claim], parsed_records: list[str]
) -> None:
    """
    Arrange: a store of 40001 elements: one dataset and its fields, with no namespace and no system.
    Act: find the missing containers; then declare the namespace and the system and find them again.
    Assert: first the namespace and the system are missing, each with the dataset as witness, the element with the
    smallest key, and the index parses the record of that witness alone, once for each container; then none is
    missing and the index parses no record.
    """
    with Atlases() as atlases, atlases.open_with_project(tmp_path).writer.begin() as connection:
        stored(connection, wide_dataset)
        parsed_records.clear()
        started = time.monotonic()
        missing = index.missing_containers(connection, build_test_project().id, CONTAINERS)
        print(f"\nquery with two missing containers: {time.monotonic() - started:.3f}s")
        witness_reads = list(parsed_records)
        stored(connection, declared([parsed("system:big"), parsed("namespace:big/s")]))
        parsed_records.clear()
        started = time.monotonic()
        none_missing = index.missing_containers(connection, build_test_project().id, CONTAINERS)
        print(f"query with no missing container: {time.monotonic() - started:.3f}s")

    assert [(key_of(container), witness) for container, witness in missing] == [
        ("namespace:big/s", wide_dataset[0]),
        ("system:big", wide_dataset[0]),
    ]
    assert witness_reads == [wide_dataset[0].id, wide_dataset[0].id]
    assert none_missing == []
    assert parsed_records == []


def test_a_witness_that_this_version_cannot_read_leaves_its_container_out(tmp_path: Path) -> None:
    """
    Arrange: two datasets in two systems that nobody declared; the record of the first dataset does not parse, as a
    newer version may write it.
    Act: find the missing containers.
    Assert: only the system of the second dataset is missing, and no error is raised.
    """
    claims = declared([parsed("dataset:new/t"), parsed("dataset:old/t")])
    with Atlases() as atlases, atlases.open_with_project(tmp_path).writer.begin() as connection:
        stored(connection, claims)
        connection.execute(update(orm.Claim).where(orm.Claim.id == claims[0].id).values(record='{"later": true}'))

        missing = index.missing_containers(connection, build_test_project().id, CONTAINERS)

    assert [(key_of(container), witness) for container, witness in missing] == [("system:old", claims[1])]


def test_the_query_and_the_references_give_the_same_path_containers(tmp_path: Path) -> None:
    """
    Arrange: a store of a field below nested namespaces, a dataset without a namespace, a declared namespace, a
    process in a system, a process in a codebase, and names that hold escaped '/' and '%'.
    Act: find the missing containers with the query, and derive them from the references of the elements.
    Assert: both give the same containers, each with the element of the smallest key, then the smallest claim id,
    as witness.
    """
    claims = declared(
        [
            parsed("field:mix/a/b/t/f"),
            parsed("dataset:mix/t2"),
            parsed("namespace:mix/a"),
            parsed("process:system:other/load"),
            parsed("process:codebase:etl/load.sql"),
            parsed("field:pct/a%25b/t%2Fu/f%2Fg"),
            parsed("namespace:pct/n%2Fx/c%25d"),
        ]
    )
    held: set[str] = set()
    holders: dict[str, list[tuple[str, ClaimId]]] = {}
    for claim in claims:
        match claim.statement:
            case (
                SystemDeclaration(ref=ref)
                | NamespaceDeclaration(ref=ref)
                | DatasetDeclaration(ref=ref)
                | FieldDeclaration(ref=ref)
                | ProcessDeclaration(ref=ref)
            ):
                held.add(key_of(ref))
                for container in path_containers(ref):
                    holders.setdefault(key_of(container), []).append((key_of(ref), claim.id))
            case statement:
                raise TypeError(f"expected the declaration of an element, got {statement.kind}")
    by_id = {claim.id: claim for claim in claims}
    expected = [
        (container, by_id[min(holders[container])[1]]) for container in sorted(holders) if container not in held
    ]

    with Atlases() as atlases, atlases.open_with_project(tmp_path).writer.begin() as connection:
        stored(connection, claims)
        missing = index.missing_containers(connection, build_test_project().id, CONTAINERS)

    assert [(key_of(container), witness) for container, witness in missing] == expected
    assert {container for container, _ in expected} == {
        "system:mix",
        "namespace:mix/a/b",
        "dataset:mix/a/b/t",
        "system:other",
        "system:pct",
        "namespace:pct/a%25b",
        "dataset:pct/a%25b/t%2Fu",
        "namespace:pct/n%2Fx",
    }
