from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import Connection, delete, func, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import WriterName
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Method,
    Passage,
    Reading,
    Reason,
    Rejected,
    Report,
    Script,
    State,
    Upheld,
    claims_quoted_in,
)
from agent_skills_mcp.atlas.db import AtlasDatabases
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.index import claim_counts
from agent_skills_mcp.atlas.sync import index_is_behind, sync_index
from agent_skills_mcp.atlas.units import document_revision, numbered_lines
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
        method=Method.stated,
    )


def synced[T](atlas: Path, read: Callable[[Connection], T]) -> T:
    """Open the database as a new server process does, sync the index, and read it in the same transaction."""
    with AtlasDatabases() as databases, databases.open(atlas).writer.begin() as connection:
        sync_index(connection, atlas)
        return read(connection)


def counts(atlas: Path) -> dict[State, int]:
    return synced(atlas, claim_counts)


def row_count(connection: Connection, table: type[orm.Base]) -> int:
    return connection.execute(select(func.count()).select_from(table)).scalar_one()


def verdict_rows(atlas: Path) -> int:
    return synced(atlas, lambda connection: row_count(connection, orm.Verdict))


def thing_keys(connection: Connection) -> list[str]:
    return list(connection.scalars(select(orm.Thing.key).order_by(orm.Thing.key)))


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

    changes = synced(tmp_path, lambda connection: connection.execute(select(func.total_changes())).scalar_one())

    assert changes == 0


def rewrite(atlas: Path, claims: list[Claim]) -> None:
    """Replace the claim file of one writer, as a git checkout of another commit does."""
    path = atlas / "claims" / "import.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(claim.model_dump_json(exclude_defaults=True) + "\n" for claim in claims), encoding="utf-8")


def test_shortened_file_rebuilds_the_index(tmp_path: Path) -> None:
    """
    Arrange: a synced index of a file with two claims, and the file rewritten with one of them.
    Act: sync.
    Assert: only the remaining claim is in the index.
    """
    rewrite(tmp_path, [declaration("crm"), declaration("erp")])
    counts(tmp_path)
    rewrite(tmp_path, [declaration("dw")])

    keys = synced(tmp_path, thing_keys)

    assert keys == ["system:dw"]


def test_rewritten_file_of_the_same_length_rebuilds_the_index(tmp_path: Path) -> None:
    """
    Arrange: a synced index of a file with one claim, and the file rewritten with a claim of the same length.
    Act: sync.
    Assert: only the new claim is in the index.
    """
    rewrite(tmp_path, [declaration("aaa")])
    counts(tmp_path)
    rewrite(tmp_path, [declaration("bbb")])

    keys = synced(tmp_path, thing_keys)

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
    Arrange: an index synced with a claim and its verdict, then its offsets deleted as a migration that changes a
    derived table deletes them, beside a derived row that no file holds.
    Act: sync.
    Assert: the row that no file holds is gone, and the claim and its verdict are loaded once.
    """
    files = AtlasFiles(tmp_path)
    crm = declaration("crm")
    files.claims.append(WriterName("a"), [crm])
    files.verdicts.append(WriterName("a"), [upheld(crm)])
    counts(tmp_path)
    with AtlasDatabases() as databases, databases.open(tmp_path).writer.begin() as connection:
        connection.execute(delete(orm.SourceFile))
        connection.execute(
            insert(orm.Reading).values(document="gone.py", revision="r0", recorded="2026-11-01T00:00:00.000000+00:00")
        )

    loaded = synced(
        tmp_path,
        lambda connection: (
            claim_counts(connection)[State.upheld],
            row_count(connection, orm.Claim),
            row_count(connection, orm.Verdict),
            row_count(connection, orm.Reading),
        ),
    )

    assert loaded == (1, 1, 1, 0)


def test_work_directory_is_ignored_by_git(tmp_path: Path) -> None:
    """
    Arrange: an atlas directory without local state.
    Act: sync.
    Assert: the work directory holds the index and a git ignore file that ignores all of it.
    """
    counts(tmp_path)

    assert (tmp_path / ".work" / "atlas.sqlite").is_file()
    assert (tmp_path / ".work" / ".gitignore").read_text() == "*\n"


def test_append_after_a_partial_last_line_cuts_it_off(tmp_path: Path) -> None:
    """
    Arrange: a claim file whose writer stopped in the middle of its second line.
    Act: append a third claim, then sync and read the file.
    Assert: the file holds the first and third claims on complete lines, and the index loads both.
    """
    files = AtlasFiles(tmp_path)
    files.claims.append(WriterName("a"), [declaration("crm")])
    path = tmp_path / "claims" / "a.jsonl"
    with path.open("ab") as file:
        file.write(declaration("erp").model_dump_json(exclude_defaults=True).encode()[:20])

    files.claims.append(WriterName("a"), [declaration("dw")])

    written = [TypeAdapter(Claim).validate_json(line) for line in numbered_lines(path.read_text(encoding="utf-8"))]
    assert [claim.statement for claim in written] == [
        declaration("crm").statement,
        declaration("dw").statement,
    ]
    assert counts(tmp_path)[State.unverified] == 2


def read_at(revision: str, hour: int, kept: tuple[Claim, ...] = ()) -> Reading:
    return Reading(
        document="codebase:billing/load.py",
        revision=revision,
        producer=Script(kind="script", name="add-sources"),
        recorded=datetime(2026, 12, 1, hour, tzinfo=UTC),
        kept=tuple(claim.id for claim in kept),
    )


def cited(name: str, revision: str) -> Claim:
    return Claim.record(
        parse({"kind": "dataset", "ref": {"kind": "dataset", "system": "crm", "path": ["public", name]}}),
        Passage(
            kind="passage",
            document="codebase:billing/load.py",
            revision=revision,
            first_line=1,
            last_line=1,
            quote=name,
        ),
        Agent(kind="agent", name="reader", model="small"),
        recorded(),
    )


def states(atlas: Path) -> dict[str, State]:
    """The state of each dataset declaration, by the last name of the dataset."""
    rows = synced(
        atlas,
        lambda connection: connection.execute(
            select(orm.Mention.key, orm.Claim.state)
            .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
            .where(orm.Claim.kind == "dataset")
        ).all(),
    )
    return {key.rsplit("/", 1)[-1]: State(state) for key, state in rows}


def declared(atlas: Path) -> list[str]:
    return synced(atlas, thing_keys)


def file_with_claims_of_one_revision(atlas: Path) -> AtlasFiles:
    """A file that was planned at revision r1, with an upheld claim and an unverified claim on it, synced."""
    files = AtlasFiles(atlas)
    files.claims.append(WriterName("decl"), [declaration("crm")])
    customer = cited("customer", "r1")
    files.claims.append(WriterName("reader"), [customer, cited("orders", "r1")])
    files.verdicts.append(WriterName("verifier"), [upheld(customer)])
    files.readings.append(WriterName("add-sources"), [read_at("r1", 9)])
    states(atlas)
    return files


def test_newer_revision_makes_the_old_claims_stale_before_a_new_claim_exists(tmp_path: Path) -> None:
    """
    Arrange: a file planned at one revision, with an upheld and an unverified claim, and an index synced with them.
    Act: plan the changed file, which records a reading of its new revision, and sync.
    Assert: both claims are stale, and the datasets they declared are no longer declared.
    """
    files = file_with_claims_of_one_revision(tmp_path)

    files.readings.append(WriterName("add-sources"), [read_at("r2", 10)])

    assert states(tmp_path) == {"customer": State.stale, "orders": State.stale}
    assert declared(tmp_path) == ["system:crm"]


def test_file_that_is_gone_makes_its_claims_stale(tmp_path: Path) -> None:
    """
    Arrange: a file planned at one revision, with claims on it, and an index synced with them.
    Act: plan again after the file was deleted, which records a reading at the revision of the empty text.
    Assert: the claims are stale.
    """
    files = file_with_claims_of_one_revision(tmp_path)

    files.readings.append(WriterName("add-sources"), [read_at(document_revision(""), 10)])

    assert states(tmp_path) == {"customer": State.stale, "orders": State.stale}


def test_unchanged_document_keeps_the_state_of_its_claims(tmp_path: Path) -> None:
    """
    Arrange: a file planned at one revision, with an upheld and an unverified claim, and an index synced with them.
    Act: record a later reading of the same revision, and sync.
    Assert: the claims keep their states, and the datasets stay declared.
    """
    files = file_with_claims_of_one_revision(tmp_path)

    files.readings.append(WriterName("add-sources"), [read_at("r1", 10)])

    assert states(tmp_path) == {"customer": State.upheld, "orders": State.unverified}
    assert declared(tmp_path) == ["dataset:crm/public/customer", "dataset:crm/public/orders", "system:crm"]


def test_claims_of_a_new_revision_are_live_while_the_old_ones_are_stale(tmp_path: Path) -> None:
    """
    Arrange: a file planned at one revision with claims on it, then planned again at a new revision.
    Act: append a claim that cites the new revision, and sync.
    Assert: the new claim is unverified, and the claims of the old revision stay stale.
    """
    files = file_with_claims_of_one_revision(tmp_path)
    files.readings.append(WriterName("add-sources"), [read_at("r2", 10)])
    states(tmp_path)

    files.claims.append(WriterName("reader"), [cited("invoices", "r2")])

    assert states(tmp_path) == {"customer": State.stale, "orders": State.stale, "invoices": State.unverified}


def test_claim_that_a_new_revision_keeps_keeps_its_state(tmp_path: Path) -> None:
    """
    Arrange: a file planned at one revision, with an upheld and an unverified claim, and an index synced with them.
    Act: record a reading of a new revision that keeps the upheld claim, and sync.
    Assert: the kept claim is still upheld and its dataset still declared; the other claim is stale.
    """
    files = file_with_claims_of_one_revision(tmp_path)

    files.readings.append(WriterName("add-sources"), [read_at("r2", 10, kept=(cited("customer", "r1"),))])

    assert states(tmp_path) == {"customer": State.upheld, "orders": State.stale}
    assert declared(tmp_path) == ["dataset:crm/public/customer", "system:crm"]


def test_claim_stays_kept_while_each_new_reading_keeps_it(tmp_path: Path) -> None:
    """
    Arrange: a file planned at one revision, then read at a second revision that keeps one claim.
    Act: record a third revision that keeps the claim again, then a fourth that does not.
    Assert: the claim is upheld after the third reading and stale after the fourth.
    """
    files = file_with_claims_of_one_revision(tmp_path)
    customer = cited("customer", "r1")
    files.readings.append(WriterName("add-sources"), [read_at("r2", 10, kept=(customer,))])

    files.readings.append(WriterName("add-sources"), [read_at("r3", 11, kept=(customer,))])
    third = states(tmp_path)["customer"]
    files.readings.append(WriterName("add-sources"), [read_at("r4", 12)])
    fourth = states(tmp_path)["customer"]

    assert (third, fourth) == (State.upheld, State.stale)


def test_rejected_claim_is_never_stale(tmp_path: Path) -> None:
    """
    Arrange: a file planned at one revision, with a claim that a verifier rejected.
    Act: record a reading of a new revision that does not keep the claim, and sync; then rebuild the index.
    Assert: the claim is rejected after the sync and after the rebuild.
    """
    files = file_with_claims_of_one_revision(tmp_path)
    orders = cited("orders", "r1")
    files.verdicts.append(
        WriterName("verifier"),
        [
            Rejected(
                outcome="rejected",
                claim=orders.id,
                producer=Agent(kind="agent", name="verifier", model="top"),
                recorded=recorded(),
                reason=Reason.not_stated,
            )
        ],
    )

    files.readings.append(WriterName("add-sources"), [read_at("r2", 10)])
    synced_state = states(tmp_path)["orders"]
    synced(tmp_path, lambda connection: connection.execute(delete(orm.SourceFile)))
    rebuilt_state = states(tmp_path)["orders"]

    assert (synced_state, rebuilt_state) == (State.rejected, State.rejected)


def test_quote_occurs_in_a_text_whose_whitespace_changed() -> None:
    """
    Arrange: a claim whose quote spans a line break, a claim that quotes 'orders', and a text that holds the
    first quote with other line breaks and indentation, and not 'orders'.
    Act: find the claims whose quote occurs in the text.
    Assert: only the first claim, because each run of whitespace counts as one space.
    """
    wrapped = Claim.record(
        cited("customer", "r1").statement,
        Passage(
            kind="passage",
            document="codebase:billing/load.py",
            revision="r1",
            first_line=1,
            last_line=2,
            quote="from public.customer  where",
        ),
        Agent(kind="agent", name="reader", model="small"),
        recorded(),
    )

    quoted = claims_quoted_in("select *\n  from public.customer\n\twhere true\n", [wrapped, cited("orders", "r1")])

    assert quoted == (wrapped.id,)


def is_behind(atlas: Path) -> bool:
    """Ask on the reader engine, as a lookup does."""
    with AtlasDatabases() as databases, databases.open(atlas).reader.connect() as connection:
        return index_is_behind(connection, atlas)


def test_index_is_behind_until_a_sync_loads_each_change(tmp_path: Path) -> None:
    """
    Arrange: a claim file, then a sync, an appended claim, a rewritten file of the same length, and a deleted file.
    Act: ask before and after each sync whether the index is behind the files.
    Assert: the index is behind after each change and current after each sync.
    """
    files = AtlasFiles(tmp_path)
    files.claims.append(WriterName("import"), [declaration("crm")])
    behind: list[bool] = [is_behind(tmp_path)]
    counts(tmp_path)
    behind.append(is_behind(tmp_path))
    files.claims.append(WriterName("import"), [declaration("erp")])
    behind.append(is_behind(tmp_path))
    counts(tmp_path)
    rewrite(tmp_path, [declaration("crm"), declaration("erx")])
    behind.append(is_behind(tmp_path))
    counts(tmp_path)
    (tmp_path / "claims" / "import.jsonl").unlink()
    behind.append(is_behind(tmp_path))
    counts(tmp_path)
    behind.append(is_behind(tmp_path))

    assert behind == [True, False, True, True, True, False]
