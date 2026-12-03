import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from agent_skills_mcp.atlas.base import WriterName
from agent_skills_mcp.atlas.claims import Agent, Claim, Report, Script, Upheld
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.index import State, claim_counts
from agent_skills_mcp.atlas.sync import synced_index
from tests.atlas_payloads import parse, system


def recorded() -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC)


def declaration(name: str) -> Claim:
    return Claim.record(
        parse({"kind": "system", "ref": system(name)}),
        Report(kind="report", origin="test", content=f"{name} is a system"),
        Script(kind="script", name="test"),
        recorded(),
    )


def upheld(claim: Claim) -> Upheld:
    return Upheld(
        outcome="upheld",
        claim=claim.id,
        producer=Agent(kind="agent", name="verifier", model="top"),
        recorded=recorded(),
        method="Asked the owner.",
    )


def counts(atlas: Path) -> dict[State, int]:
    with synced_index(atlas) as connection:
        return claim_counts(connection)


def verdict_rows(atlas: Path) -> int:
    with synced_index(atlas) as connection:
        (count,) = connection.execute("select count(*) from verdict").fetchone()
        return count


def test_sync_loads_what_two_writers_append_after_the_last_sync(tmp_path: Path) -> None:
    """
    Arrange: two writers append claims and a verdict, the index is synced, and both writers append again.
    Act: sync again.
    Assert: every claim is loaded once, and the claims with a verdict are upheld.
    """
    files = AtlasFiles(tmp_path)
    first, second, third = declaration("crm"), declaration("erp"), declaration("dw")
    files.claims.append(WriterName("a"), [first])
    files.claims.append(WriterName("b"), [second])
    files.verdicts.append(WriterName("b"), [upheld(first)])
    counts(tmp_path)
    files.claims.append(WriterName("a"), [third])
    files.verdicts.append(WriterName("a"), [upheld(third)])

    synced = counts(tmp_path)

    assert synced[State.upheld] == 2
    assert synced[State.unverified] == 1
    assert verdict_rows(tmp_path) == 2


def test_repeated_sync_loads_nothing(tmp_path: Path) -> None:
    """
    Arrange: an index synced with a claim file and a verdict file.
    Act: sync again without a change to the files.
    Assert: the sync changes no row of the index.
    """
    files = AtlasFiles(tmp_path)
    crm = declaration("crm")
    files.claims.append(WriterName("a"), [crm])
    files.verdicts.append(WriterName("a"), [upheld(crm)])
    counts(tmp_path)

    with synced_index(tmp_path) as connection:
        changes = connection.total_changes

    assert changes == 0


def test_shortened_file_rebuilds_the_index(tmp_path: Path) -> None:
    """
    Arrange: a synced index of a file with two claims, and the file rewritten with one of them.
    Act: sync.
    Assert: only the remaining claim is in the index.
    """
    files = AtlasFiles(tmp_path)
    files.claims.replace(WriterName("import"), [declaration("crm"), declaration("erp")])
    counts(tmp_path)
    files.claims.replace(WriterName("import"), [declaration("dw")])

    with synced_index(tmp_path) as connection:
        keys = [key for (key,) in connection.execute("select key from thing")]

    assert keys == ["system:dw"]


def test_rewritten_file_of_the_same_length_rebuilds_the_index(tmp_path: Path) -> None:
    """
    Arrange: a synced index of a file with one claim, and the file rewritten with a claim of the same length.
    Act: sync.
    Assert: only the new claim is in the index.
    """
    files = AtlasFiles(tmp_path)
    files.claims.replace(WriterName("import"), [declaration("aaa")])
    counts(tmp_path)
    files.claims.replace(WriterName("import"), [declaration("bbb")])

    with synced_index(tmp_path) as connection:
        keys = [key for (key,) in connection.execute("select key from thing")]

    assert keys == ["system:bbb"]


def test_partial_last_line_waits_until_it_is_complete(tmp_path: Path) -> None:
    """
    Arrange: a claim file whose last line a writer has only half written.
    Act: sync, then finish the line and sync again.
    Assert: the first sync loads only the complete line, and the second sync loads the finished one.
    """
    files = AtlasFiles(tmp_path)
    files.claims.append(WriterName("a"), [declaration("crm")])
    line = declaration("erp").model_dump_json(exclude_defaults=True).encode() + b"\n"
    path = tmp_path / "claims" / "a.jsonl"
    with path.open("ab") as file:
        file.write(line[:20])

    before = counts(tmp_path)
    with path.open("ab") as file:
        file.write(line[20:])
    after = counts(tmp_path)

    assert before[State.unverified] == 1
    assert after[State.unverified] == 2


def test_syncs_that_run_together_load_each_line_once(tmp_path: Path) -> None:
    """
    Arrange: claim and verdict files that no index has loaded.
    Act: sync from several connections at the same time.
    Assert: each verdict line is stored once.
    """
    files = AtlasFiles(tmp_path)
    claims = [declaration(f"system-{number}") for number in range(50)]
    files.claims.append(WriterName("a"), claims)
    files.verdicts.append(WriterName("b"), [upheld(claim) for claim in claims])

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(counts, [tmp_path] * 4))

    assert verdict_rows(tmp_path) == 50


def test_outdated_index_is_rebuilt(tmp_path: Path) -> None:
    """
    Arrange: an index file whose schema version is not the current one.
    Act: sync.
    Assert: the claims of the files are loaded into the current schema.
    """
    AtlasFiles(tmp_path).claims.append(WriterName("a"), [declaration("crm")])
    (tmp_path / ".work").mkdir()
    old = sqlite3.connect(tmp_path / ".work" / "index.sqlite")
    old.execute("create table claim (id text)")
    old.commit()
    old.close()

    assert counts(tmp_path)[State.unverified] == 1


def test_work_directory_is_ignored_by_git(tmp_path: Path) -> None:
    """
    Arrange: an atlas directory without local state.
    Act: sync.
    Assert: the work directory holds the index and a git ignore file that ignores all of it.
    """
    counts(tmp_path)

    assert (tmp_path / ".work" / "index.sqlite").is_file()
    assert (tmp_path / ".work" / ".gitignore").read_text() == "*\n"
