import json
import zipfile
from pathlib import Path

from agent_skills_mcp.atlas.claims import Method, Person, Reason, Rejected, Upheld
from agent_skills_mcp.settings import ResultLimit, ResultUnit
from tests.atlas_db import fill
from tests.atlas_payloads import dataset
from tests.conftest import ToolCaller
from tests.test_atlas_export import extractor, from_user, moment, read_in, shop, statements
from tests.test_atlas_track_tools import make_caller, refusal


def test_two_exports_of_one_atlas_write_the_same_bytes(data_dir: Path, tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop and one claim of each statement kind.
    Act: export it twice to two paths.
    Assert: the archives and the lists of statements not exported are equal byte for byte.
    """
    fill(data_dir, [*shop(), *statements()])
    first, second = tmp_path / "first.zip", tmp_path / "second.zip"

    call_tool("atlas_export", {"path": str(first)})
    call_tool("atlas_export", {"path": str(second)})

    assert first.read_bytes() == second.read_bytes()
    assert (tmp_path / "first.zip.not-exported.jsonl").read_bytes() == (
        tmp_path / "second.zip.not-exported.jsonl"
    ).read_bytes()


def test_the_export_counts_what_it_wrote_and_lists_a_rejected_claim(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas with the shop, the default glossary that the store adds with the project, and a rejected
    description of a dataset.
    Act: export it.
    Assert: the result names the archive, counts entities, relationships and statements, and says validation
    passed; the list beside the archive has the rejected claim with its reason.
    """
    wrong = read_in(
        {"kind": "description", "subject": dataset("crm", "public", "customer"), "text": "Wrong."}, "etl/copy.py"
    )
    verdict = Rejected(
        outcome="rejected", claim=wrong.id, producer=extractor(), recorded=moment(1), reason=Reason.not_stated
    )
    fill(data_dir, [*shop(), wrong], [verdict])
    archive = tmp_path / "atlas.zip"

    result = call_tool("atlas_export", {"path": str(archive)})

    lines = result.splitlines()
    assert lines[0].startswith(f"wrote {archive}: Apache Atlas 2.5.0 archive, ")
    assert lines[2] == f"statements: {len(shop()) + 1} exported, 1 not exported (rejected 1)"
    assert lines[-1] == "validation: passed"
    listed = (tmp_path / "atlas.zip.not-exported.jsonl").read_text().splitlines()
    assert [json.loads(line) for line in listed] == [{"claim": wrong.id, "kind": "description", "reason": "rejected"}]


def keys_in(text: str) -> set[str]:
    """Every key of every JSON object in the text, at any depth."""
    keys: set[str] = set()

    def collect(pairs: list[tuple[str, object]]) -> dict[str, object]:
        keys.update(key for key, _ in pairs)
        return dict(pairs)

    json.loads(text, object_pairs_hook=collect)
    return keys


def test_an_archive_holds_no_confidence_and_no_verification(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas with the shop and one claim of each statement kind, a term assignment among them, and a
    verdict of a person that upholds one claim.
    Act: export it.
    Assert: no entity, relationship or custom attribute in the archive has a key confidence or verification.
    """
    claims = [*shop(), *statements()]
    verdict = Upheld(
        outcome="upheld",
        claim=statements()[0].id,
        producer=Person(kind="person", name="ann"),
        recorded=moment(1),
        method=Method.stated,
    )
    fill(data_dir, claims, [verdict])
    archive = tmp_path / "atlas.zip"

    call_tool("atlas_export", {"path": str(archive)})

    with zipfile.ZipFile(archive) as opened:
        keys = {key for name in opened.namelist() for key in keys_in(opened.read(name).decode())}
    assert "customAttributes" in keys
    assert keys & {"confidence", "verification"} == set()


def test_a_conflict_in_the_list_names_the_selected_claim_and_the_deciding_step(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas with the shop, a description of a dataset in the user's words, and an earlier description of
    it in code.
    Act: export it.
    Assert: the list beside the archive has the description in code with the reason conflict, the user's claim as
    the selected one, and the person step.
    """
    subject = dataset("crm", "public", "customer")
    in_code = read_in({"kind": "description", "subject": subject, "text": "From code."}, "etl/copy.py", minutes=-5)
    by_user = from_user({"kind": "description", "subject": subject, "text": "The user's words."})
    fill(data_dir, [*shop(), in_code, by_user])
    archive = tmp_path / "atlas.zip"

    call_tool("atlas_export", {"path": str(archive)})

    listed = (tmp_path / "atlas.zip.not-exported.jsonl").read_text().splitlines()
    assert [json.loads(line) for line in listed] == [
        {
            "cause": "single-value choice",
            "claim": in_code.id,
            "kind": "description",
            "reason": "conflict",
            "selected": by_user.id,
            "step": "person",
        }
    ]


def test_export_refuses_a_path_whose_folder_does_not_exist(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas with the shop.
    Act: export it to a path in a folder that does not exist.
    Assert: refused, and nothing is written.
    """
    fill(data_dir, shop())

    refused = refusal(call_tool, "atlas_export", {"path": str(tmp_path / "missing" / "atlas.zip")})

    assert "its folder does not exist" in refused
    assert not (tmp_path / "missing").exists()


def test_export_and_gaps_refuse_an_empty_atlas(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: no atlas.
    Act: export, and ask for the gap report.
    Assert: both refuse, saying that the atlas has no claims.
    """
    exported = refusal(call_tool, "atlas_export", {"path": str(tmp_path / "atlas.zip")})
    gaps = refusal(call_tool, "atlas_export_gaps", {})

    assert "has no claims" in exported
    assert "has no claims" in gaps


def test_the_gap_report_lists_unlinked_assets_and_gap_statements(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the shop and one claim of each statement kind.
    Act: ask for the gap report.
    Assert: it lists the datasets without a term, the terms without an asset and the gap statement.
    """
    fill(data_dir, [*shop(), *statements()])

    report = call_tool("atlas_export_gaps", {})

    assert "datasets and fields without a term:\n  dataset:crm/public/customer\n" in report
    assert "terms without a dataset or field:\n  concept:buyer\n  concept:party\n" in report
    assert report.splitlines()[-2] == "gaps in force:"
    assert report.splitlines()[-1].startswith(
        "  dataset:crm/public/customer_copy has no known meaning (not_parsed) | c-"
    )


def test_each_page_of_the_gap_report_fits_the_result_limit(tmp_path: Path) -> None:
    """
    Arrange: an atlas with the shop and one claim of each statement kind, on a server with a small result limit.
    Act: read every page of the gap report.
    Assert: more than one page, each within the limit, and the pages together give the report of a server
    without a limit.
    """
    data_dir = tmp_path / "data"
    limited = make_caller(data_dir, [ResultLimit(unit=ResultUnit.bytes, default=600, source="test")])
    fill(data_dir, [*shop(), *statements()])

    pages = [limited("atlas_export_gaps", {})]
    while pages[-1].splitlines()[-1].startswith("page "):
        pages.append(limited("atlas_export_gaps", {"page": len(pages) + 1}))

    given = [line for page in pages for line in page.splitlines() if not line.startswith("page ")]
    assert len(pages) > 1
    assert all(len(page.encode()) <= 600 for page in pages)
    assert given == make_caller(data_dir)("atlas_export_gaps", {}).splitlines()
