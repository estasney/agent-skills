from pathlib import Path

from agent_skills_mcp.atlas import index
from tests.atlas_db import Atlases, build_test_project
from tests.test_atlas_container_query import declared, parsed


def test_a_refresh_reads_the_record_of_a_claim_once(tmp_path: Path, parsed_records: list[str]) -> None:
    """
    Arrange: a field declaration.
    Act: add it to the index, which refreshes its state.
    Assert: the index parses the record of the claim once.
    """
    [claim] = declared([parsed("field:crm/public/customer/id")])
    with Atlases() as atlases, atlases.open_with_project(tmp_path).writer.begin() as connection:
        parsed_records.clear()

        index.add_records(connection, build_test_project().id, [claim])

    assert parsed_records.count(claim.id) == 1
