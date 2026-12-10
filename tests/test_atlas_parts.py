import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.inference import same_word, words_equal_to
from agent_skills_mcp.atlas.survey import FoldedTexts
from tests.atlas_db import locate_project, whole_documents
from tests.test_atlas_build_tools import task_id_of
from tests.test_atlas_track_tools import ToolCaller, refusal, shop_rows, write_files


def declare_parts(
    call_tool: ToolCaller,
    base: Mapping[str, object],
    parts: Mapping[str, Sequence[str]],
    *,
    origin: str = "/repos/etl",
    descriptions: Mapping[str, str] | None = None,
) -> str:
    """Declare each part by its key with its prefixes, and a description of each part that `descriptions` names."""
    declarations: list[dict[str, object]] = [
        {"kind": "part", "ref": key, "prefixes": list(prefixes)} for key, prefixes in parts.items()
    ]
    described: list[dict[str, object]] = [
        {"kind": "description", "subject": key, "text": text} for key, text in (descriptions or {}).items()
    ]
    statements = [*declarations, *described]
    return call_tool(
        "atlas_declare",
        {**base, "statements": statements, "origin": origin, "content": "the folders", "agent": "a", "model": "m"},
    )


def parts_on_the_map(call_tool: ToolCaller, base: Mapping[str, object]) -> dict[str, str]:
    """By each listed document, the end of its map line after the line count and the thing it is about."""
    return {
        line.split(" ", 1)[0]: line.rsplit(", ", 1)[1]
        for line in call_tool("atlas_map", base).splitlines()
        if line.startswith("codebase:")
    }


def tracked_etl(tmp_path: Path, call_tool: ToolCaller, files: Mapping[str, str]) -> tuple[Path, dict[str, object]]:
    """A repo etl with the files, tracked and read."""
    etl = write_files(tmp_path / "etl", files)
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": sorted(files)})
    call_tool("atlas_read_tracked", base)
    return etl, base


def test_a_file_belongs_to_the_part_with_the_longest_prefix_that_holds_its_path(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo with a file at its root, one in a folder and one in a folder of that folder.
    Act: declare a part over the whole repo, one over the folder and one over the inner folder; list the map.
    Assert: the declaration is recorded, and each file is on the map with the part of the longest prefix.
    """
    files = {"main.sql": "select 1\n", "jobs/load.sql": "select 2\n", "jobs/daily/run.sql": "select 3\n"}
    _, base = tracked_etl(tmp_path, call_tool, files)

    declared = declare_parts(
        call_tool,
        base,
        {"part:etl/all": [""], "part:etl/jobs": ["jobs/"], "part:etl/daily": ["./jobs/daily"]},
    )

    assert declared == "Recorded 3 claims."
    assert parts_on_the_map(call_tool, base) == {
        "codebase:etl/main.sql": "part part:etl/all",
        "codebase:etl/jobs/load.sql": "part part:etl/jobs",
        "codebase:etl/jobs/daily/run.sql": "part part:etl/daily",
    }


def test_a_prefix_that_another_part_of_the_codebase_holds_is_refused(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a repo with a part over the folder jobs.
    Act: declare another part over jobs; declare the first part again over jobs and its own new folder.
    Assert: the other part is refused, naming the prefix and the part that holds it; the first part may repeat its
    own prefix.
    """
    _, base = tracked_etl(tmp_path, call_tool, {"jobs/load.sql": "select 1\n", "lib/util.sql": "select 2\n"})
    declare_parts(call_tool, base, {"part:etl/jobs": ["jobs"]})

    refused = refusal(
        call_tool,
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "part", "ref": "part:etl/loads", "prefixes": ["jobs"]}],
            "origin": "/repos/etl",
            "content": "the folders",
            "agent": "a",
            "model": "m",
        },
    )
    again = declare_parts(call_tool, base, {"part:etl/jobs": ["jobs", "lib"]})

    assert "the prefix 'jobs' belongs to part:etl/jobs already: one prefix belongs to one part" in refused
    assert again == "Recorded 1 claims."


def test_a_part_that_a_person_declares_wins_and_holds_after_a_file_changes(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo with an agent's parts: one over the whole repo, one over the folder jobs.
    Act: the user declares the part jobs over the folder jobs/daily only; the agent declares jobs over jobs again;
    a file of jobs/daily changes and is read again.
    Assert: the map follows the user's part, before and after the change of the file.
    """
    files = {"jobs/load.sql": "select 1\n", "jobs/daily/run.sql": "select 2\n"}
    etl, base = tracked_etl(tmp_path, call_tool, files)
    declare_parts(call_tool, base, {"part:etl/all": [""], "part:etl/jobs": ["jobs"]})
    expected = {
        "codebase:etl/jobs/load.sql": "part part:etl/all",
        "codebase:etl/jobs/daily/run.sql": "part part:etl/jobs",
    }

    declare_parts(call_tool, base, {"part:etl/jobs": ["jobs/daily"]}, origin="user")
    declare_parts(call_tool, base, {"part:etl/jobs": ["jobs"]})
    before = parts_on_the_map(call_tool, base)
    write_files(etl, {"jobs/daily/run.sql": "select 3\nfrom t\n"})
    call_tool("atlas_read_tracked", base)
    after = parts_on_the_map(call_tool, base)

    assert before == expected
    assert after == expected


def test_plan_refuses_a_file_of_a_repo_without_a_part_and_accepts_a_batch_with_two_parts(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo with a file in jobs and one in lib, read, without parts, and a transcript.
    Act: plan the three documents in one batch; declare a part for each folder and plan the same batch again.
    Assert: the first plan is refused with the count of the files of the repo without a part, and the tools; the
    transcript needs no part; the second plan takes the batch with the files of two parts.
    """
    _, base = tracked_etl(tmp_path, call_tool, {"jobs/load.sql": "select 1\n", "lib/util.sql": "select 2\n"})
    transcript = write_files(tmp_path / "meetings", {"kickoff.txt": "Ann: hello\n"}) / "kickoff.txt"
    call_tool("atlas_track_transcript", {**base, "path": str(transcript)})
    batches = [{"name": "all", "slices": whole_documents(call_tool("atlas_map", base))}]

    without_part = refusal(call_tool, "atlas_plan", {**base, "batches": batches})
    declare_parts(call_tool, base, {"part:etl/jobs": ["jobs"], "part:etl/lib": ["lib"]})
    planned = call_tool("atlas_plan", {**base, "batches": batches})

    assert without_part.splitlines() == [
        "Refused:",
        "- 2 waiting files of tracked repos belong to no part: declare the parts that cover them with atlas_declare; "
        "atlas_survey counts the files that no part covers",
    ]
    assert planned == "Planned 3 extract tasks in 1 batches."


def test_the_task_text_of_a_file_gives_the_description_of_the_source_and_of_its_part(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo with a description, a described part over jobs and a part over lib without a description.
    Act: plan one file of each part and claim each task.
    Assert: the task of jobs gives the context with both descriptions and says that it is no evidence; the task of
    lib gives the description of the source alone.
    """
    _, base = tracked_etl(tmp_path, call_tool, {"jobs/load.sql": "select 1\n", "lib/util.sql": "select 2\n"})
    declare_parts(
        call_tool,
        base,
        {"part:etl/jobs": ["jobs"], "part:etl/lib": ["lib"]},
        descriptions={"codebase:etl": "Loads the shop orders.", "part:etl/jobs": "The nightly jobs."},
    )
    slices = whole_documents(call_tool("atlas_map", base))
    call_tool(
        "atlas_plan",
        {**base, "batches": [{"name": "jobs", "slices": slices[:1]}, {"name": "lib", "slices": slices[1:]}]},
    )
    claim = {**base, "kind": "extract", "agent": "atlas-extractor", "model": "m"}

    jobs = call_tool("atlas_claim_task", {**claim, "batch": "jobs"}).splitlines()
    lib = call_tool("atlas_claim_task", {**claim, "batch": "lib"}).splitlines()

    header = "context, what the source and the part of this file do (no evidence):"
    assert jobs[jobs.index(header) : jobs.index(header) + 3] == [
        header,
        "  the source codebase:etl: Loads the shop orders.",
        "  the part part:etl/jobs: The nightly jobs.",
    ]
    assert lib[lib.index(header) : lib.index(header) + 2] == [
        header,
        "  the source codebase:etl: Loads the shop orders.",
    ]
    assert not any(line.startswith("  the part ") for line in lib)
    assert task_id_of(lib[0]) != task_id_of(jobs[0])


def test_the_survey_gives_each_part_with_held_names_and_the_setup_questions_of_the_build_report(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a source shop whose rows file declares the dataset crm/customer; a concept churn with the abbreviation
    CHN; a repo etl whose files name customer and CHN, with one part over jobs and a mapped connection without a
    scope; a repo crm whose file names customer.
    Act: survey etl, and ask for the report of a build.
    Assert: the survey has each part with its header in order, the folders with counts and languages, the held
    dataset and concept with their counts of files, the other repo with one shared dataset, the part and the count
    of files in no part, and the setup questions of the report of the build.
    """
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    files = {"jobs/load.sql": "select * from customer\n", "jobs/churn.py": "chn = 1\n", "lib/util.sql": "select 2\n"}
    etl = write_files(tmp_path / "etl", files)
    crm = write_files(tmp_path / "crm", {"read.sql": "select * from customer\n"})
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_source", {**base, "name": "shop", "catalog_path": str(rows)})
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": sorted(files)})
    call_tool("atlas_track_repo", {**base, "path": str(crm), "files": ["read.sql"]})
    call_tool("atlas_read_tracked", base)
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "system_kind", "subject": "system:shop", "system_kind": "relational_database"},
                {"kind": "concept", "ref": "concept:churn", "definition": "A customer who left."},
                {"kind": "abbreviation", "concept": "concept:churn", "text": "CHN"},
            ],
            "origin": "user",
            "content": "churn, CHN for short",
            "agent": "a",
            "model": "m",
        },
    )
    call_tool(
        "atlas_map_connections",
        {**base, "connections": [{"identifier": "engine", "system": "system:shop"}]},
    )
    declare_parts(call_tool, base, {"part:etl/jobs": ["jobs"]}, descriptions={"part:etl/jobs": "The nightly jobs."})

    survey = call_tool("atlas_survey", {**base, "codebase": "codebase:etl"}).splitlines()
    report = call_tool("atlas_build_report", base).splitlines()

    assert survey[:14] == [
        "survey of codebase:etl",
        "folders, each with its files, lines, languages and stored summaries:",
        "  jobs: 2 files, 2 lines, py, sql",
        "  lib: 1 file, 1 line, sql",
        "held datasets that another source declares and that the text names, with the files that name each:",
        "  dataset:shop/crm/customer: 1 file",
        "held concepts that the text names by a name or an abbreviation, with the files that name each:",
        "  concept:churn: 1 file",
        "other codebases of the project that name the same datasets:",
        "  codebase:crm: 1 shared dataset",
        "parts:",
        "  part:etl/jobs over 'jobs': The nightly jobs.",
        "  1 tracked file in no part",
        "setup questions:",
    ]
    assert survey[14:] == [f"  {line}" for line in report if re.match(r"\d+\. ", line)]
    assert survey[14].startswith("  1. connection engine") and survey[14].endswith(
        "which parts of system:shop does it reach?"
    )
    assert survey[15:] == ["  1. Which database product is system:shop?"]


def test_the_survey_lists_a_fixed_number_of_summaries_for_each_folder_and_counts_the_others(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo with twelve files in one folder, each with a stored summary.
    Act: survey the repo.
    Assert: the folder lists ten summaries, then the count of the two left out.
    """
    files = {f"jobs/job{number:02}.sql": f"select {number}\n" for number in range(12)}
    etl = write_files(tmp_path / "etl", files)
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl)})
    summaries = {path: f"Selects {number}." for number, path in enumerate(sorted(files))}
    call_tool("atlas_record_summaries", {**base, "key": "codebase:etl", "summaries": summaries})
    call_tool("atlas_track_repo", {**base, "path": str(etl), "files": sorted(files)})
    call_tool("atlas_read_tracked", base)

    survey = call_tool("atlas_survey", {**base, "codebase": "codebase:etl"}).splitlines()

    folder = survey[survey.index("  jobs: 12 files, 12 lines, sql") + 1 :]
    assert folder[:10] == [f"    job{number:02}.sql: Selects {number}." for number in range(10)]
    assert folder[10] == "    (2 more summary lines left out)"


def test_the_survey_of_a_repo_added_before_a_read_takes_the_text_of_its_files_from_disk(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo tracked without chosen files, never read, and a declared concept churn.
    Act: survey the repo.
    Assert: the survey counts the files that the repo lists, names the concept by the text on disk, and counts the
    files in no part.
    """
    etl = write_files(tmp_path / "etl", {"jobs/churn.sql": "select churn\nfrom t\n", "main.py": "run()\n"})
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    call_tool("atlas_track_repo", {**base, "path": str(etl)})
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "concept", "ref": "concept:churn"}],
            "origin": "user",
            "content": "churn",
            "agent": "a",
            "model": "m",
        },
    )

    survey = call_tool("atlas_survey", {**base, "codebase": "codebase:etl"}).splitlines()

    assert "  .: 1 file, 1 line, py" in survey
    assert "  jobs: 1 file, 2 lines, sql" in survey
    assert "  concept:churn: 1 file" in survey
    assert "  2 tracked files in no part" in survey


def test_a_folder_of_transcripts_tracks_each_text_file_and_names_each_file_left_out(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a folder with two text files, one in a subfolder, and a file that is not UTF-8 text.
    Act: track the folder as transcripts.
    Assert: the result counts two transcripts, names each by its path below the folder, and names the file left out
    with its reason; the map lists both transcripts.
    """
    folder = write_files(tmp_path / "meetings", {"kickoff.txt": "Ann: hello\n", "q1/review.txt": "Bob: bye\n"})
    (folder / "photo.txt").write_bytes(b"\xff\xfe\x00")
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}

    tracked = call_tool("atlas_track_transcript", {**base, "path": str(folder)}).splitlines()
    mapped = call_tool("atlas_map", base)

    assert tracked[0] == f"Tracked 2 transcripts below {folder}. Call atlas_map, then atlas_plan, to extract them."
    assert any(line.startswith("Tracked transcript:kickoff and stored ") for line in tracked)
    assert any(line.startswith("Tracked transcript:q1-review and stored ") for line in tracked)
    assert tracked[-2] == "Left out 1 file:"
    assert tracked[-1] == f"  photo.txt: {folder / 'photo.txt'} is not UTF-8 text"
    assert "transcript:kickoff/kickoff.txt" in mapped
    assert "transcript:q1-review/review.txt" in mapped


def test_the_export_leaves_out_each_claim_of_a_part_and_keeps_the_description_of_the_codebase(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a repo with a description and a described part.
    Act: export the atlas.
    Assert: the list of statements not exported holds the declaration and the description of the part, each with
    the reason part of a codebase, and not the description of the codebase.
    """
    _, base = tracked_etl(tmp_path, call_tool, {"jobs/load.sql": "select 1\n"})
    declare_parts(
        call_tool,
        base,
        {"part:etl/jobs": ["jobs"]},
        descriptions={"codebase:etl": "Loads the shop orders.", "part:etl/jobs": "The nightly jobs."},
    )
    archive = tmp_path / "atlas.zip"

    call_tool("atlas_export", {**base, "path": str(archive)})

    listed = [json.loads(line) for line in (tmp_path / "atlas.zip.not-exported.jsonl").read_text().splitlines()]
    assert sorted((entry["kind"], entry["reason"]) for entry in listed) == [
        ("description", "part of a codebase"),
        ("part", "part of a codebase"),
    ]


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("StockItem", "SELECT * FROM Warehouse.StockItems;", ["load.sql"]),
        ("Customers", "INSERT INTO Dimension.Customer (Name)", ["load.sql"]),
        ("City", "JOIN Application.Cities AS c", ["load.sql"]),
        ("stock_item", "FROM [Stock Items]", ["load.sql"]),
        ("Stock Item", "the stock, and the item", []),
        ("Order", "ALTER TABLE Sales.Reorders", []),
        ("id", "SELECT id FROM t", []),
    ],
)
def test_a_name_names_a_file_by_its_words_in_singular_or_plural_form(
    name: str, text: str, expected: Sequence[str]
) -> None:
    """
    Arrange: one file with a text.
    Act: ask for the files that the name names.
    Assert: the file is named when the words of the name follow each other in it, with or without a plural ending.
    """
    files = FoldedTexts({"load.sql": text}).files_naming([name])

    assert sorted(files) == list(expected)


@pytest.mark.parametrize("word", ["city", "cities", "class", "classes", "item", "items", "status"])
def test_the_words_equal_to_a_word_are_the_words_that_the_exact_inference_holds_equal(word: str) -> None:
    """
    Arrange: a word and a list of other words.
    Act: take the words equal to the word.
    Assert: another word is in them when the exact inference holds the two equal, and only then.
    """
    others = ["city", "cities", "citys", "class", "classes", "clas", "item", "items", "itemes", "status", "statuses"]

    assert {other for other in others if other in words_equal_to(word)} == {
        other for other in others if same_word(word, other)
    }
