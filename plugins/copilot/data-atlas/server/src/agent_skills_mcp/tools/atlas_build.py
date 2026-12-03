import asyncio
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, assert_never

from fastmcp.exceptions import ValidationError
from fastmcp.tools import Tool, ToolResult
from fastmcp.tools.function_tool import FunctionTool
from pydantic import AfterValidator, Field, TypeAdapter
from pydantic import ValidationError as PydanticValidationError

from agent_skills_mcp.atlas.base import Text
from agent_skills_mcp.atlas.boundary import Accepted, Refused, validation_problems
from agent_skills_mcp.atlas.claims import Agent, Person, Report, State
from agent_skills_mcp.atlas.db import AtlasDatabases
from agent_skills_mcp.atlas.declaration import ControlledStatement
from agent_skills_mcp.atlas.index import NamedDataset
from agent_skills_mcp.atlas.ledger import (
    ClaimedTask,
    DoneTask,
    EndedLease,
    FailedTask,
    JudgingTask,
    LeaseId,
    PendingTask,
    ReviewsPlanned,
    SupersededTask,
    TaskKind,
)
from agent_skills_mcp.atlas.refs import HomeRef, SystemRef
from agent_skills_mcp.atlas.render import bracketed
from agent_skills_mcp.atlas.review import Judged, Judgment, judging_line, new_claim_line
from agent_skills_mcp.atlas.service import (
    Assignment,
    AtlasProgress,
    AtlasService,
    CatalogImported,
    DatasetsAdded,
    Extracted,
    JudgmentsRecorded,
    Refusal,
    Reviewed,
    SourcesAdded,
    WrongTask,
)
from agent_skills_mcp.atlas.submission import Finding
from agent_skills_mcp.deps import (
    GetAtlasDatabasesDep,
    GetServerSettingsDep,
    borrow_atlas_databases,
    borrow_server_settings,
)
from agent_skills_mcp.models.atlas import (
    AbsolutePath,
    AgentName,
    AtlasDir,
    GlobPattern,
    ModelName,
    SubmittedTaskId,
)
from agent_skills_mcp.models.base import parse_slug
from agent_skills_mcp.models.names import Slug
from agent_skills_mcp.settings import AtlasSettings, ServerSettings
from agent_skills_mcp.text_tools import plain_tool
from agent_skills_mcp.tools.atlas_lookup import missing_atlas


def opened_service(atlas_dir: Path, databases: AtlasDatabases, settings: AtlasSettings) -> AtlasService | ToolResult:
    """The service on the database of the atlas directory, or the refusal of a directory that does not exist."""
    if not atlas_dir.is_dir():
        return missing_atlas(atlas_dir)
    return AtlasService(atlas_dir, databases.open(atlas_dir), settings)


def problem_lines(problems: Sequence[str], limit: int) -> list[str]:
    more = [f"- ({len(problems) - limit} more problems)"] if len(problems) > limit else []
    return [*(f"- {problem}" for problem in problems[:limit]), *more]


def refused(problems: Sequence[str], limit: int) -> ToolResult:
    return ToolResult(content="\n".join(("Refused:", *problem_lines(problems, limit))), is_error=True)


def wrong_task_text(wrong: WrongTask) -> str:
    match wrong.task:
        case None:
            return f"No task {wrong.lease}."
        case PendingTask():
            return f"Task {wrong.lease} is not claimed. Call atlas_claim_task."
        case ClaimedTask():
            return f"Task {wrong.lease} waits for findings, not judgments."
        case JudgingTask():
            return (
                f"Task {wrong.lease} already has your findings and takes no more. Call atlas_submit_judgments with "
                "one judgment for each claim that the result of your findings listed."
            )
        case DoneTask():
            return f"Task {wrong.lease} is done."
        case FailedTask():
            return f"Task {wrong.lease} failed."
        case SupersededTask():
            return (
                f"The document of task {wrong.lease} changed since the task was planned, so the task ended without "
                "a result. Claim the next task."
            )
        case _:
            assert_never(wrong.task)


def refusal_result(outcome: Refusal | WrongTask | EndedLease, limit: int) -> ToolResult:
    match outcome:
        case Refusal(problems=problems, attempts_left=0):
            head = "Refused, and the task failed. Go to the next task."
        case Refusal(problems=problems, attempts_left=left):
            head = f"Refused. Correct each problem and submit again. Attempts left: {left}."
        case WrongTask():
            return ToolResult(content=wrong_task_text(outcome), is_error=True)
        case EndedLease(lease=lease):
            return ToolResult(
                content=f"Task {lease} is no longer yours: its lease ended and another worker claimed it. "
                "Claim the next task.",
                is_error=True,
            )
        case _:
            assert_never(outcome)
    return ToolResult(content="\n".join((head, *problem_lines(problems, limit))), is_error=True)


def dataset_line(dataset: NamedDataset) -> str:
    """A field is shown by its name only: its key is the dataset's path with the name added."""
    prefix = f"field:{dataset.key.removeprefix('dataset:')}/"
    names = ", ".join(field.removeprefix(prefix) for field in dataset.fields)
    return f"{dataset.key} fields {names}" if names else dataset.key


def assignment_text(assignment: Assignment) -> str:
    task = assignment.task
    unit = task.unit
    about = "" if task.about == unit.document else f" about {task.about}"
    return "\n".join(
        (
            f"task {task.lease}: {unit.document}{about}",
            *(f"{number}: {line}" for number, line in enumerate(unit.lines, start=unit.first_line)),
            *((f"declared: {' '.join(assignment.declared)}",) if assignment.declared else ()),
            *(
                line
                for dataset in assignment.datasets
                for line in (
                    dataset_line(dataset),
                    *(f"  {rule.rule} {rule.status}{bracketed(rule.expression)}" for rule in dataset.rules),
                )
            ),
            *((f"({assignment.left_out} more keys left out)",) if assignment.left_out else ()),
        )
    )


def progress_text(progress: AtlasProgress, limit: int) -> str:
    by_kind = {
        kind: ", ".join(f"{count.state} {count.count}" for count in progress.tasks.counts if count.kind is kind)
        for kind in TaskKind
    }
    claims = ", ".join(f"{state} {progress.claims[state]}" for state in State)
    failed = progress.tasks.failed
    failed_lines = (
        f"failed {task.kind} {task.unit.document} L{task.unit.first_line}-L{task.unit.last_line}: "
        + "; ".join(task.problems[:1])
        + (f" (and {len(task.problems) - 1} more problems)" if len(task.problems) > 1 else "")
        for task in failed[:limit]
    )
    more = (f"({len(failed) - limit} more failed tasks)",) if len(failed) > limit else ()
    return "\n".join(
        (
            *(f"{kind}: {text or 'none'}" for kind, text in by_kind.items()),
            f"claims: {claims}",
            *failed_lines,
            *more,
        )
    )


def findings_that_parse(findings: object) -> dict[int, Finding]:
    """
    The findings of a submission that parse on their own, by position. The validation of the whole call already
    named the problems of the others.
    """
    try:
        items = TypeAdapter(list[object]).validate_python(findings)
    except PydanticValidationError:
        return {}
    parsed: dict[int, Finding] = {}
    for position, item in enumerate(items):
        try:
            parsed[position] = Finding.model_validate(item)
        except PydanticValidationError:
            continue
    return parsed


def refuse_arguments(
    arguments: Mapping[str, object], problems: tuple[str, ...], settings: ServerSettings, databases: AtlasDatabases
) -> ToolResult:
    limit = settings.atlas.listed_problems
    try:
        atlas_dir = TypeAdapter(AtlasDir).validate_python(arguments.get("atlas_dir"))
        lease = TypeAdapter(LeaseId).validate_python(arguments.get("task_id"))
    except PydanticValidationError:
        # The problems already name the bad atlas_dir or task_id, or the tool takes no task.
        return refused(problems, limit)
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            return refusal_result(
                service.refuse(lease, problems, findings_that_parse(arguments.get("findings"))), limit
            )
        case _ as unreachable:
            assert_never(unreachable)


class SubmissionTool(FunctionTool):
    """
    A submission whose arguments do not parse never reaches the function. This tool still answers with one short
    line per problem, and the refusal costs an attempt on the task when the call names a task id that parses.
    """

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except ValidationError as error:
            match error.__cause__:
                case PydanticValidationError() as cause:
                    problems = validation_problems(cause)
                case _:
                    raise
        with borrow_server_settings() as settings, borrow_atlas_databases() as databases:
            return await asyncio.to_thread(refuse_arguments, arguments, problems, settings, databases)


@SubmissionTool.from_function
def atlas_declare(
    atlas_dir: AtlasDir,
    statements: Annotated[
        list[ControlledStatement],
        Field(min_length=1, description="Declarations, names, descriptions, concept relations and rule scopes."),
    ],
    origin: Annotated[Text, Field(description="Who stated them, such as the user or a document.")],
    content: Annotated[Text, Field(description="What they stated, in their own words.")],
    agent: AgentName,
    model: ModelName,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Record statements that a person made: systems, codebases, concepts and other declarations, names,
    descriptions, concept relations and rule scopes. Write each thing as its key, as the tools print it; in a
    name, write '%' as %25 and '/' as %2F. Returns the count of recorded claims, or the problems.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.declare(
        statements,
        Report(kind="report", origin=origin, content=content),
        Agent(kind="agent", name=agent, model=model),
        datetime.now(UTC),
    )
    match result:
        case Accepted(claims=claims):
            return ToolResult(content=f"Recorded {len(claims)} claims.")
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_import_catalog(
    atlas_dir: AtlasDir,
    rows_file: Annotated[AbsolutePath, Field(description="Absolute path of the rows file of one system.")],
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Import the catalog metadata of one declared system from a rows file: JSON Lines, one object per line, whose
    `kind` is `dataset` (system, path, optional description and definition, the SQL of a view), `field` (system,
    path of its dataset, field, optional data_type and description), `foreign_key` (system, path, fields,
    target_path, target_fields, columns in key order) or `routine` (system, path, optional description and
    definition, its source). `system` is the system's bare name, `path` lists the names from the system down to the
    dataset or routine, such as database, schema and table, and an empty text must be null.
    A new import of the system makes the claims of the earlier one stale where they differ.
    Returns the counts of new claims, definitions, definitions gone since the last import and planned extract
    tasks, or the bad lines.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    try:
        content = rows_file.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return ToolResult(content=f"Could not read {rows_file}: {error}", is_error=True)
    result = service.import_catalog(content, datetime.now(UTC))
    match result:
        case CatalogImported(claims=claims, definitions=definitions, gone=gone, new_tasks=new_tasks):
            return ToolResult(
                content=f"Imported {claims} new claims and {definitions} definitions. {gone} definitions are gone. "
                f"Planned {new_tasks} extract tasks."
            )
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_add_sources(
    atlas_dir: AtlasDir,
    home: Annotated[HomeRef, Field(description="The key of a declared system or codebase, such as codebase:etl.")],
    root: Annotated[AbsolutePath, Field(description="Absolute path of the directory that holds its files.")],
    patterns: Annotated[
        list[GlobPattern],
        Field(min_length=1, description="Glob patterns relative to the root, such as **/*.sql."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Plan extract tasks for the text files below the root that match a pattern. Call it again after files change:
    the claims on a changed file become stale, and so do the claims on a file that an earlier call found with one
    of the same patterns and that is gone. Returns the counts of files, of skipped files that are not text, of
    gone files, and of new tasks.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    try:
        result = service.add_sources(home, root, patterns, datetime.now(UTC))
    except OSError as error:
        return ToolResult(content=f"Could not read the sources: {error}", is_error=True)
    match result:
        case SourcesAdded(files=files, not_text=not_text, gone=gone, new_tasks=new_tasks):
            return ToolResult(
                content=f"Read {files} files and skipped {not_text} that are not text. {gone} files are gone. "
                f"Planned {new_tasks} extract tasks."
            )
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_add_datasets(
    atlas_dir: AtlasDir,
    system: Annotated[SystemRef, Field(description="The key of a declared system, such as system:shop.")],
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Plan one extract task for each dataset of the system, on a rendering of what the atlas knows of the dataset:
    its names and descriptions, the processes that write it, its sources, the rules in force and its fields.
    The claims on an earlier rendering that differs become stale. Returns the counts of datasets, of datasets
    gone since the last call, and of new tasks.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.add_datasets(system, datetime.now(UTC))
    match result:
        case DatasetsAdded(datasets=datasets, gone=gone, new_tasks=new_tasks):
            return ToolResult(
                content=f"Rendered {datasets} datasets. {gone} datasets are gone. Planned {new_tasks} extract tasks."
            )
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_plan_reviews(
    atlas_dir: AtlasDir,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Plan a review task for each unit whose lines unverified claims of agents or people cite. A unit is reviewed
    once, so the claims that its verifier adds stay unverified. Returns the count of new tasks.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    planned: ReviewsPlanned = service.plan_reviews()
    unknown = f" {planned.unknown_units} cited passages have no unit in the ledger." if planned.unknown_units else ""
    return ToolResult(content=f"Planned {planned.new_tasks} review tasks.{unknown}")


@plain_tool
def atlas_progress(
    atlas_dir: AtlasDir,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """Return the task counts by kind and state, the failed tasks with their last problems, and claim counts by state."""
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            return ToolResult(content=progress_text(service.progress(), settings.atlas.listed_problems))
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_claim_task(
    atlas_dir: AtlasDir,
    kind: TaskKind,
    agent: AgentName,
    model: ModelName,
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Claim the next task of the kind. You never get the review of a unit that you extracted. Returns the task id,
    the document and the thing it is about, the unit as numbered lines, and the declared things that findings may
    mention: a line of keys (the systems, codebases and the concepts that the unit names, or every concept for a
    dataset rendering), then each other dataset that the unit names with the names of its fields there and the
    rules in force for it. Or says that no task remains.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    assignment = service.claim_task(kind, Agent(kind="agent", name=agent, model=model), datetime.now(UTC))
    if assignment is None:
        return ToolResult(content=f"No {kind} task remains.")
    return ToolResult(content=assignment_text(assignment))


@SubmissionTool.from_function
def atlas_submit_findings(
    atlas_dir: AtlasDir,
    task_id: SubmittedTaskId,
    findings: Annotated[
        list[Finding],
        Field(description="One finding per statement that the unit shows. An empty list is valid."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Submit findings for a claimed task. Write each thing as its key, as the tools print it; in a name, write '%'
    as %25 and '/' as %2F. Returns the count of accepted claims, or the problems to correct. For a review task,
    the claims that the findings did not reproduce, which then need judgments, and your new claims with their ids.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    outcome = service.submit_findings(task_id, findings, datetime.now(UTC))
    match outcome:
        case Extracted(claims=claims):
            return ToolResult(content=f"Accepted {claims} claims. Task done.")
        case Reviewed(comparison=comparison):
            head = f"Upheld {len(comparison.upheld)} claims and added {len(comparison.new_claims)}."
            if not comparison.to_judge:
                return ToolResult(content=f"{head} Task done.")
            new = (
                ("Your new claims:", *(new_claim_line(claim) for claim in comparison.new_claims))
                if comparison.new_claims
                else ()
            )
            return ToolResult(
                content="\n".join(
                    (f"{head} Judge each claim below:", *(judging_line(claim) for claim in comparison.to_judge), *new)
                )
            )
        case Refusal() | WrongTask() | EndedLease():
            return refusal_result(outcome, settings.atlas.listed_problems)
        case _:
            assert_never(outcome)


@SubmissionTool.from_function
def atlas_submit_judgments(
    atlas_dir: AtlasDir,
    task_id: SubmittedTaskId,
    judgments: Annotated[
        list[Judgment], Field(description="One judgment for each claim that atlas_submit_findings listed.")
    ],
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Submit one judgment for each listed claim of a review task. Returns the count of verdicts, or the problems.
    Refused if your lease ended and another worker claimed the task.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    outcome = service.submit_judgments(task_id, judgments, datetime.now(UTC))
    match outcome:
        case JudgmentsRecorded(verdicts=verdicts):
            return ToolResult(content=f"Recorded {verdicts} verdicts. Task done.")
        case Refusal() | WrongTask() | EndedLease():
            return refusal_result(outcome, settings.atlas.listed_problems)
        case _:
            assert_never(outcome)


@SubmissionTool.from_function
def atlas_record_verdicts(
    atlas_dir: AtlasDir,
    judgments: Annotated[list[Judgment], Field(min_length=1, description="One judgment for each decided claim.")],
    person: Annotated[
        Slug,
        AfterValidator(parse_slug),
        Field(description="The bare name of the person who decided, such as jane-doe."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    databases: AtlasDatabases = GetAtlasDatabasesDep,
) -> ToolResult:
    """
    Record a person's decisions on claims of the atlas, such as contested ones. Any claim id is accepted, and a
    replacement may be any claim of the atlas. Returns the count of verdicts, or the problems.
    """
    match opened_service(atlas_dir, databases, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.record_verdicts(judgments, Person(kind="person", name=person), datetime.now(UTC))
    match result:
        case Judged(verdicts=verdicts):
            return ToolResult(content=f"Recorded {len(verdicts)} verdicts.")
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


ATLAS_BUILD_TOOLS: list[Tool] = [
    atlas_declare,
    atlas_import_catalog,
    atlas_add_sources,
    atlas_add_datasets,
    atlas_plan_reviews,
    atlas_progress,
    atlas_claim_task,
    atlas_submit_findings,
    atlas_submit_judgments,
    atlas_record_verdicts,
]
