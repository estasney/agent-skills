import json
import re
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path, PurePosixPath

import pytest
from fastmcp import Client
from sqlalchemy import func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.ledger import TaskState
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings
from skillbuild.build import build
from tests.atlas_db import Atlases, whole_documents
from tests.atlas_score import Counted, Measure, Reference, main, read_store_facts, score
from tests.conftest import ToolCaller, run, tool_caller
from tests.test_atlas_build_tools import task_id_of


def fixture_corpus() -> Path:
    return Path(__file__).parent / "atlas_fixture"


@dataclass(frozen=True)
class FixedRun:
    """A run over a copy of the fixture corpus: its folders, its project, and the results that the tests read."""

    data_dir: Path
    working_dir: Path
    project: str
    survey: str
    report: str
    gaps: str
    export: str

    @property
    def store(self) -> Path:
        return self.data_dir / "atlas.sqlite"

    @property
    def archive(self) -> Path:
        return self.data_dir / f"{self.project}-atlas-export.zip"


def claimed_tasks(call_tool: ToolCaller, base: dict[str, object], kind: str, batch: str, agent: str) -> Iterator[str]:
    """
    Claim the tasks of one batch one by one: the caller answers each claimed task before the next claim. Stops when
    the batch has no task left, or when a claim gives no new task.
    """
    while (
        text := call_tool("atlas_claim_task", {**base, "kind": kind, "batch": batch, "agent": agent, "model": "m"})
    ).startswith("task "):
        yield text


def run_without_guidance(root: Path) -> FixedRun:
    """
    Copy the fixture corpus, then run a whole build through the tools, with the fixed output of the workers in place
    of agents: track, read, survey and declare the picture as the agent, extract, review, infer, then the report, the
    gap report and the export.
    """
    corpus = root / "corpus"
    shutil.copytree(fixture_corpus(), corpus)
    data_dir = root / "data"
    data_dir.mkdir()
    (data_dir / "settings.yaml").write_text("vexicon: false\n")
    working_dir = root / "work"
    working_dir.mkdir()
    call_tool = tool_caller(data_dir)
    project = call_tool("atlas_locate", {"working_dir": str(working_dir)})
    base: dict[str, object] = {"project": project}
    repo = corpus / "repo"
    files = sorted(path.relative_to(repo).as_posix() for path in repo.rglob("*") if path.is_file())
    call_tool("atlas_track_repo", {**base, "path": str(repo), "files": files})
    call_tool("atlas_track_source", {**base, "name": "shopdb", "catalog_path": str(corpus / "catalog.jsonl")})
    call_tool("atlas_track_documents", {**base, "path": str(corpus / "glossary.md")})
    call_tool("atlas_track_transcript", {**base, "path": str(corpus / "transcript.txt")})
    call_tool("atlas_map_connections", {**base, "repo": "codebase:repo", "connections": [{"system": "system:shopdb"}]})
    call_tool("atlas_read_tracked", base)
    survey = call_tool("atlas_survey", {**base, "codebase": "codebase:repo"})
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "description", "subject": "codebase:repo", "text": "The schema and the jobs of the shop."},
                {"kind": "part", "ref": "part:repo/all", "prefixes": [""]},
                {"kind": "description", "subject": "part:repo/all", "text": "Creates and loads the shop tables."},
            ],
            "origin": str(repo),
            "content": "the folders and the files of the survey",
            "agent": "atlas-orchestrator",
            "model": "m",
        },
    )
    # The glossary declares the concepts that the other documents name, so its slice comes first.
    slices = sorted(
        whole_documents(call_tool("atlas_map", base)),
        key=lambda found: not str(found["document"]).startswith("documents:"),
    )
    call_tool("atlas_plan", {**base, "batches": [{"name": "all", "slices": slices}]})
    findings = corpus / "findings"
    for claimed in claimed_tasks(call_tool, base, "extract", "all", "atlas-extractor"):
        document = claimed.splitlines()[0].split(" ")[2]
        fixed = json.loads((findings / f"{PurePosixPath(document).name}.json").read_text(encoding="utf-8"))
        call_tool("atlas_submit_findings", {**base, "task_id": task_id_of(claimed), "findings": fixed})
    call_tool("atlas_plan_reviews", base)
    for claimed in claimed_tasks(call_tool, base, "review", "all", "atlas-verifier"):
        task = {**base, "task_id": task_id_of(claimed)}
        to_judge = re.findall(
            r"^(c-[0-9a-f]{16}):", call_tool("atlas_submit_findings", {**task, "findings": []}), re.MULTILINE
        )
        if to_judge:
            judgments = [{"outcome": "upheld", "claim": claim, "method": "stated"} for claim in to_judge]
            call_tool("atlas_submit_judgments", {**task, "judgments": judgments})
    call_tool("atlas_add_datasets", {**base, "system": "system:shopdb"})
    call_tool("atlas_infer", base)
    call_tool("atlas_plan_inference", base)
    inferences = json.loads((findings / "inferences.json").read_text(encoding="utf-8"))
    for batch in re.findall(r"^open infer batch (\S+): \d+$", call_tool("atlas_progress", base), re.MULTILINE):
        for claimed in claimed_tasks(call_tool, base, "infer", batch, "atlas-reasoner"):
            dataset = claimed.splitlines()[0].split(": ", 1)[1]
            submitted = {**base, "task_id": task_id_of(claimed), "findings": inferences.get(dataset, [])}
            call_tool("atlas_submit_inferences", submitted)
    call_tool("atlas_infer", base)
    return FixedRun(
        data_dir=data_dir,
        working_dir=working_dir,
        project=project,
        survey=survey,
        report=call_tool("atlas_report", base),
        gaps=call_tool("atlas_export_gaps", base),
        export=call_tool("atlas_export", base),
    )


@pytest.fixture(scope="module")
def fixed_run(tmp_path_factory: pytest.TempPathFactory) -> FixedRun:
    return run_without_guidance(tmp_path_factory.mktemp("fixed-run"))


@dataclass(frozen=True)
class SecondRun:
    """The results of a second run on a copy of the data of the fixed run, with the claim rows before and after."""

    before: list[tuple[str, str | None]]
    after: list[tuple[str, str | None]]
    reviews: str
    inferred: str
    inference_plan: str
    archive: Path


def claim_rows(data_dir: Path) -> list[tuple[str, str | None]]:
    with Atlases() as atlases, atlases.open(data_dir).reader.connect() as connection:
        return [
            (claim_id, state)
            for claim_id, state in connection.execute(select(orm.Claim.id, orm.Claim.state).order_by(orm.Claim.id))
        ]


@pytest.fixture(scope="module")
def second_run(fixed_run: FixedRun, tmp_path_factory: pytest.TempPathFactory) -> SecondRun:
    data_dir = tmp_path_factory.mktemp("second-run") / "data"
    shutil.copytree(fixed_run.data_dir, data_dir)
    before = claim_rows(data_dir)
    call_tool = tool_caller(data_dir)
    base = {"project": call_tool("atlas_locate", {"working_dir": str(fixed_run.working_dir)})}
    call_tool("atlas_read_tracked", base)
    reviews = call_tool("atlas_plan_reviews", base)
    inferred = call_tool("atlas_infer", base)
    inference_plan = call_tool("atlas_plan_inference", base)
    call_tool("atlas_export", base)
    return SecondRun(
        before=before,
        after=claim_rows(data_dir),
        reviews=reviews,
        inferred=inferred,
        inference_plan=inference_plan,
        archive=data_dir / fixed_run.archive.name,
    )


def section_items(text: str, header: str) -> list[str]:
    """The indented lines below a header line of a result, up to the next line that is not indented."""
    lines = text.splitlines()
    following = lines[lines.index(header) + 1 :] if header in lines else []
    return list(takewhile(lambda line: line.startswith("  "), following))


def test_a_run_without_user_guidance_reaches_the_report_and_the_export(fixed_run: FixedRun) -> None:
    """
    Arrange: a copy of the fixture corpus.
    Act: track, read, survey and declare the picture as the agent, extract, review and infer through the tools with
    the fixed output of the workers, then ask for the report, the gap report and the export.
    Assert: the survey of the repo without a picture counts its files in no part; no task is open or failed; no
    claim has a person as producer; the report starts with its count line; the export passes validation, or each
    failure that it counts is a line of the gap report.
    """
    # The reader engine does not read the task table.
    with Atlases() as atlases, atlases.open(fixed_run.data_dir).writer.connect() as connection:
        states = set(connection.scalars(select(orm.Task.state).distinct()))
        by_person = list(connection.scalars(select(orm.Claim.id).where(orm.Claim.producer_kind == "person")))
    failures = re.fullmatch(
        r"validation: (\d+) failures; atlas_export_gaps lists them", fixed_run.export.splitlines()[-1]
    )
    listed = [
        *section_items(fixed_run.gaps, "validation failures:"),
        *section_items(fixed_run.gaps, "missing required fields:"),
    ]

    assert fixed_run.survey.splitlines()[0] == "survey of codebase:repo"
    assert re.search(r"^  [1-9]\d* tracked files? in no part$", fixed_run.survey, re.MULTILINE)
    assert states.isdisjoint({TaskState.pending, TaskState.claimed, TaskState.judging, TaskState.failed})
    assert by_person == []
    assert fixed_run.report.splitlines()[0].startswith(("conflicts: ", "no conflict: "))
    assert fixed_run.export.splitlines()[-1] == "validation: passed" or (
        failures is not None and int(failures.group(1)) == len(listed)
    )


def test_the_scoring_command_scores_the_store_of_the_fixed_run(
    fixed_run: FixedRun, capsys: pytest.CaptureFixture[str]
) -> None:
    """
    Arrange: the store of the fixed run and the reference model of the corpus.
    Act: score the store, and run the command on it.
    Assert: each term, term assignment and derivation is found, and each concept, meaning and lifted derivation of
    the store matches the reference; the command prints one line for each kind and exits with 0.
    """
    reference = Reference.model_validate_json((fixture_corpus() / "reference.json").read_text(encoding="utf-8"))

    scored = score(read_store_facts(fixed_run.store), reference)
    exit_code = main([str(fixed_run.store)])

    assert scored.terms == Measure(recall=Counted(4, 4), precision=Counted(4, 4))
    assert scored.term_assignments == Measure(recall=Counted(4, 4), precision=Counted(4, 4))
    assert scored.derivations == Measure(recall=Counted(2, 2), precision=Counted(4, 4))
    assert (exit_code, capsys.readouterr().out.splitlines()) == (
        0,
        [
            "terms: recall 4 of 4, precision 4 of 4",
            "term assignments: recall 4 of 4, precision 4 of 4",
            "derivations: recall 2 of 2, precision 4 of 4",
        ],
    )


def test_the_fixture_corpus_holds_one_repository_one_catalog_one_transcript_one_document_and_a_reference() -> None:
    """
    Arrange: the fixture corpus.
    Act: list its files and parse its reference model.
    Assert: the repository, the catalog, the glossary, the transcript and the fixed worker output exist, and the
    reference holds its terms, term assignments, derivations and steps.
    """
    corpus = fixture_corpus()
    files = [
        "repo/README.md",
        "repo/etl/a_build.py",
        "repo/etl/b_adjust.py",
        "repo/etl/c_query.py",
        "repo/etl/d_load.py",
        "repo/etl/e_cleanup.py",
        "repo/etl/run.py",
        "repo/models.py",
        "repo/sql/active_customers.sql",
        "catalog.jsonl",
        "glossary.md",
        "transcript.txt",
        "reference.json",
        "findings/inferences.json",
    ]

    reference = Reference.model_validate_json((corpus / "reference.json").read_text(encoding="utf-8"))

    assert [name for name in files if not (corpus / name).is_file()] == []
    assert (
        len(reference.terms),
        len(reference.term_assignments),
        len(reference.derivations),
        len(reference.steps),
    ) == (4, 4, 2, 4)


def test_a_second_run_on_unchanged_sources_adds_no_statement_and_removes_none(second_run: SecondRun) -> None:
    """
    Arrange: a copy of the data of the fixed run.
    Act: read the tracked sources again, plan reviews, infer, and plan inference.
    Assert: no review, join, merge or infer task is new, and the claim rows with their states are as before.
    """
    assert second_run.reviews == "Planned 0 review tasks."
    assert second_run.inferred.startswith("Stated 0 new inferred joins.")
    assert "Stated 0 new merges by exact rules." in second_run.inferred
    assert second_run.inference_plan.startswith("Planned 0 infer tasks")
    assert second_run.after == second_run.before


def test_a_second_run_keeps_each_qualified_name_and_identifier(fixed_run: FixedRun, second_run: SecondRun) -> None:
    """
    Arrange: the export of the fixed run, and the export after a second run on a copy of its data.
    Act: read both archives.
    Assert: they are equal byte for byte.
    """
    assert second_run.archive.read_bytes() == fixed_run.archive.read_bytes()


def test_a_worker_that_reads_source_text_has_only_claim_submit_and_search_tools(tmp_path: Path, data_dir: Path) -> None:
    """
    Arrange: a fresh build of every harness, and the tools of the server.
    Act: read the tool list of each rendered atlas agent file.
    Assert: the extractor and the verifier have only the tools that claim a task, submit and search, with the tool
    prefix of the harness, and each tool of each atlas agent is an atlas tool of the server.
    """

    async def tool_names() -> set[str]:
        async with Client(
            build_server(ServerSettings(data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0"))
        ) as client:
            return {tool.name for tool in await client.list_tools() if tool.name.startswith("atlas_")}

    server_tools = run(tool_names())
    harnesses = build(Path(__file__).resolve().parents[1], tmp_path)

    for harness in harnesses:
        prefix = harness.variables.tool_prefix.replace("{plugin}", "data-atlas")
        agents = tmp_path / harness.plugins_dir / "data-atlas" / harness.agents.directory
        tools = {
            path.name.removesuffix(harness.agents.suffix): re.findall(
                r"^tools: (.*)$", path.read_text(encoding="utf-8"), re.MULTILINE
            )[0].split(", ")
            for path in agents.glob(f"atlas-*{harness.agents.suffix}")
        }

        assert sorted(tools["atlas-extractor"]) == sorted(
            f"{prefix}{name}" for name in ("atlas_claim_task", "atlas_submit_findings", "atlas_find")
        )
        assert sorted(tools["atlas-verifier"]) == sorted(
            f"{prefix}{name}"
            for name in ("atlas_claim_task", "atlas_submit_findings", "atlas_submit_judgments", "atlas_find")
        )
        assert {
            agent: [
                tool for tool in listed if not tool.startswith(prefix) or tool.removeprefix(prefix) not in server_tools
            ]
            for agent, listed in tools.items()
        } == {agent: [] for agent in tools}


def test_no_lookup_shows_a_score_or_a_level_of_a_statement(fixed_run: FixedRun) -> None:
    """
    Arrange: the store of the fixed run.
    Act: look up one thing of each kind, each concept, a search, the trace of the order totals both ways, its rules,
    the report, the gap report and the coverage.
    Assert: no result names a confidence, a score, a probability or a likelihood, or holds a percent sign, and each
    fact line of a lookup of a thing, of a concept and of an upstream trace cites a claim id.
    """
    with Atlases() as atlases, atlases.open(fixed_run.data_dir).reader.connect() as connection:
        one_of_each_kind = list(connection.scalars(select(func.min(orm.Thing.key)).group_by(orm.Thing.kind)))
        concepts = list(connection.scalars(select(orm.Thing.key).where(orm.Thing.kind == "concept")))
    call_tool = tool_caller(fixed_run.data_dir)
    project = {"project": fixed_run.project}
    totals = {**project, "key": "dataset:shopdb/shop/order_totals"}

    with_facts = [
        *(call_tool("atlas_about", {**project, "key": key}) for key in one_of_each_kind),
        *(call_tool("atlas_concept", {**project, "key": key}) for key in concepts),
        call_tool("atlas_upstream", totals),
    ]
    others = [
        call_tool("atlas_find", {**project, "text": "net order value"}),
        call_tool("atlas_downstream", totals),
        call_tool("atlas_rules", totals),
        call_tool("atlas_report", project),
        call_tool("atlas_export_gaps", project),
        call_tool("atlas_coverage", project),
    ]

    levels = re.compile(r"confidence|score|probability|likelihood|%", re.IGNORECASE)
    assert [found for text in (*with_facts, *others) for found in levels.findall(text)] == []
    assert [
        line
        for text in with_facts
        for line in text.splitlines()
        if " | " in line and re.search(r"\bc-[0-9a-f]{16}\b", line) is None
    ] == []


def test_each_acceptance_condition_names_tests_that_exist() -> None:
    """
    Arrange: the section of acceptance conditions of the design document.
    Act: read each condition and the tests that it names.
    Assert: it holds 19 numbered conditions, each names at least one test as `file::test_name`, and each named file
    is under tests/ and defines a function of that name.
    """
    tests = Path(__file__).parent
    document = (tests.parent / "docs" / "data-atlas" / "model.md").read_text(encoding="utf-8")
    section = re.split(r"^## \d+\. Acceptance conditions$", document, flags=re.MULTILINE)[1].split("\n## ", 1)[0]
    conditions = re.findall(r"^(\d+)\. (.*)$", section, re.MULTILINE)

    named = {number: re.findall(r"`([\w.]+)::(\w+)`", text.split("Tests:", 1)[-1]) for number, text in conditions}

    def defined(file: str, name: str) -> bool:
        path = tests / file
        return (
            path.is_file() and re.search(rf"^def {name}\(", path.read_text(encoding="utf-8"), re.MULTILINE) is not None
        )

    assert [number for number, _ in conditions] == [str(number) for number in range(1, 20)]
    assert [number for number, found in named.items() if not found] == []
    assert [f"{file}::{name}" for found in named.values() for file, name in found if not defined(file, name)] == []
