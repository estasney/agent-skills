import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, assert_never

from fastmcp.exceptions import ValidationError
from fastmcp.tools import Tool, ToolResult
from fastmcp.tools.function_tool import FunctionTool
from pydantic import AfterValidator, Field, PlainValidator, TypeAdapter, WithJsonSchema
from pydantic import ValidationError as PydanticValidationError

from agent_skills_mcp.atlas.base import Text, parse_slug
from agent_skills_mcp.atlas.claims import Agent, Report
from agent_skills_mcp.atlas.declaration import ControlledStatement
from agent_skills_mcp.atlas.index import State
from agent_skills_mcp.atlas.ledger import (
    ClaimedTask,
    DoneTask,
    FailedTask,
    JudgingTask,
    PendingTask,
    ReviewsPlanned,
    TaskId,
    TaskKind,
)
from agent_skills_mcp.atlas.refs import CodebaseRef, SystemRef
from agent_skills_mcp.atlas.review import Judgment, judging_line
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
from agent_skills_mcp.atlas.submission import Accepted, Finding, Refused, validation_problems
from agent_skills_mcp.deps import GetServerSettingsDep, borrow_server_settings
from agent_skills_mcp.models.atlas import AtlasDir, parse_atlas_dir
from agent_skills_mcp.models.base import parse_slug as make_slug
from agent_skills_mcp.models.names import Slug
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.text_tools import plain_tool


def parse_pattern(pattern: str) -> str:
    parts = PurePosixPath(pattern).parts
    if not parts or PurePosixPath(pattern).is_absolute() or ".." in parts:
        raise ValueError("must be a glob pattern relative to the root, without '..'")
    return pattern


def parse_home_key(value: object) -> SystemRef | CodebaseRef:
    match value:
        case str() if value.startswith("system:"):
            return SystemRef(kind="system", system=parse_slug(value.removeprefix("system:")))
        case str() if value.startswith("codebase:"):
            return CodebaseRef(kind="codebase", codebase=parse_slug(value.removeprefix("codebase:")))
        case _:
            raise ValueError("must be the key of a system or codebase, such as system:shop or codebase:etl")


def parse_system_key(value: object) -> SystemRef:
    match value:
        case str() if value.startswith("system:"):
            return SystemRef(kind="system", system=parse_slug(value.removeprefix("system:")))
        case _:
            raise ValueError("must be the key of a system, such as system:shop")


AbsolutePath = Annotated[Path, AfterValidator(parse_atlas_dir)]
AgentName = Annotated[Slug, AfterValidator(make_slug), Field(description="Your agent name, such as atlas-extractor.")]
ModelName = Annotated[Text, Field(description="The model you run on, such as haiku.")]
SubmittedTaskId = Annotated[TaskId, Field(description="The task id that atlas_claim_task printed.")]


def refused(problems: tuple[str, ...]) -> ToolResult:
    return ToolResult(content="Refused:\n" + "\n".join(f"- {problem}" for problem in problems), is_error=True)


def refusal_result(outcome: Refusal | WrongTask) -> ToolResult:
    match outcome:
        case Refusal(problems=problems, attempts_left=0):
            head = "Refused, and the task failed. Go to the next task."
        case Refusal(problems=problems, attempts_left=left):
            head = f"Refused. Correct each problem and submit again. Attempts left: {left}."
        case WrongTask():
            return ToolResult(content=wrong_task_text(outcome), is_error=True)
        case _:
            assert_never(outcome)
    return ToolResult(content="\n".join((head, *(f"- {problem}" for problem in problems))), is_error=True)


def wrong_task_text(wrong: WrongTask) -> str:
    match wrong.task:
        case None:
            return f"No task {wrong.task_id}."
        case PendingTask():
            return f"Task {wrong.task_id} is not claimed. Call atlas_claim_task."
        case ClaimedTask():
            return f"Task {wrong.task_id} waits for findings, not judgments."
        case JudgingTask():
            return f"Task {wrong.task_id} waits for judgments of its listed claims."
        case DoneTask():
            return f"Task {wrong.task_id} is done."
        case FailedTask():
            return f"Task {wrong.task_id} failed."
        case _:
            assert_never(wrong.task)


def assignment_text(assignment: Assignment) -> str:
    unit = assignment.task.unit
    numbered = (f"{number}: {line}" for number, line in enumerate(unit.lines, start=unit.first_line))
    declared = (f"declared: {' '.join(assignment.declared)}",) if assignment.declared else ()
    return "\n".join((f"task {assignment.task.id}: {unit.document}", *numbered, *declared))


def progress_text(progress: AtlasProgress) -> str:
    by_kind = {
        kind: ", ".join(f"{count.state} {count.count}" for count in progress.tasks.counts if count.kind is kind)
        for kind in TaskKind
    }
    claims = ", ".join(f"{state} {progress.claims[state]}" for state in State)
    failed = (
        f"failed task {task.id} {task.kind} {task.unit.document} L{task.unit.first_line}-L{task.unit.last_line}: "
        + "; ".join(task.problems)
        for task in progress.tasks.failed
    )
    return "\n".join((*(f"{kind}: {text or 'none'}" for kind, text in by_kind.items()), f"claims: {claims}", *failed))


@plain_tool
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
) -> ToolResult:
    """
    Record statements that a person made: systems, codebases, concepts and other declarations, names,
    descriptions, concept relations and rule scopes. Returns the count of recorded claims, or the problems.
    """
    result = AtlasService(atlas_dir, settings.atlas).declare(
        statements,
        Report(kind="report", origin=origin, content=content),
        Agent(kind="agent", name=agent, model=model),
        datetime.now(UTC),
    )
    match result:
        case Accepted(claims=claims):
            return ToolResult(content=f"Recorded {len(claims)} claims.")
        case Refused(problems=problems):
            return refused(problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_import_catalog(
    atlas_dir: AtlasDir,
    rows_file: Annotated[AbsolutePath, Field(description="Absolute path of the rows file of one system.")],
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """
    Import the catalog metadata of one declared system from a rows file: JSON Lines, one object per line, whose
    `kind` is `dataset` (system, path, optional description and definition, the SQL of a view), `field` (system,
    path of its dataset, field, optional data_type and description), `foreign_key` (system, path, fields,
    target_path, target_fields, columns in key order) or `routine` (system, path, optional description and
    definition, its source). `system` is the system's slug, `path` lists the names from the system down to the
    dataset or routine, such as database, schema and table, and an empty text must be null.
    Returns the counts of new claims, definitions and planned extract tasks, or the bad lines.
    """
    try:
        content = rows_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return ToolResult(content=f"Could not read {rows_file}: {error}", is_error=True)
    result = AtlasService(atlas_dir, settings.atlas).import_catalog(content, datetime.now(UTC))
    match result:
        case CatalogImported(claims=claims, definitions=definitions, new_tasks=new_tasks):
            return ToolResult(
                content=f"Imported {claims} new claims and {definitions} definitions. Planned {new_tasks} extract tasks."
            )
        case Refused(problems=problems):
            return refused(problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_add_sources(
    atlas_dir: AtlasDir,
    home: Annotated[
        SystemRef | CodebaseRef,
        PlainValidator(parse_home_key),
        WithJsonSchema(
            {"type": "string", "description": "The key of a declared system or codebase, such as codebase:etl."}
        ),
    ],
    root: Annotated[AbsolutePath, Field(description="Absolute path of the directory that holds its files.")],
    patterns: Annotated[
        list[Annotated[str, AfterValidator(parse_pattern)]],
        Field(min_length=1, description="Glob patterns relative to the root, such as **/*.sql."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """
    Plan extract tasks for the text files below the root that match a pattern. Returns the counts of files, of
    skipped files that are not text, and of new tasks.
    """
    try:
        result = AtlasService(atlas_dir, settings.atlas).add_sources(home, root, patterns)
    except OSError as error:
        return ToolResult(content=f"Could not read the sources: {error}", is_error=True)
    match result:
        case SourcesAdded(files=files, not_text=not_text, new_tasks=new_tasks):
            return ToolResult(
                content=f"Read {files} files and skipped {not_text} that are not text. Planned {new_tasks} extract tasks."
            )
        case Refused(problems=problems):
            return refused(problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_add_datasets(
    atlas_dir: AtlasDir,
    system: Annotated[
        SystemRef,
        PlainValidator(parse_system_key),
        WithJsonSchema({"type": "string", "description": "The key of a declared system, such as system:shop."}),
    ],
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """
    Plan one extract task for each dataset of the system, on a rendering of the dataset and its fields as the atlas
    knows them. Returns the counts of datasets and new tasks.
    """
    result = AtlasService(atlas_dir, settings.atlas).add_datasets(system)
    match result:
        case DatasetsAdded(datasets=datasets, new_tasks=new_tasks):
            return ToolResult(content=f"Rendered {datasets} datasets. Planned {new_tasks} extract tasks.")
        case Refused(problems=problems):
            return refused(problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_plan_reviews(atlas_dir: AtlasDir, settings: ServerSettings = GetServerSettingsDep) -> ToolResult:
    """
    Plan a review task for each unit whose lines unverified claims of agents or people cite. Returns the count of
    new tasks.
    """
    planned: ReviewsPlanned = AtlasService(atlas_dir, settings.atlas).plan_reviews()
    unknown = f" {planned.unknown_units} cited passages have no unit in the ledger." if planned.unknown_units else ""
    return ToolResult(content=f"Planned {planned.new_tasks} review tasks.{unknown}")


@plain_tool
def atlas_progress(atlas_dir: AtlasDir, settings: ServerSettings = GetServerSettingsDep) -> ToolResult:
    """Return the task counts by kind and state, each failed task with its last problems, and claim counts by state."""
    return ToolResult(content=progress_text(AtlasService(atlas_dir, settings.atlas).progress()))


@plain_tool
def atlas_claim_task(
    atlas_dir: AtlasDir,
    kind: TaskKind,
    agent: AgentName,
    model: ModelName,
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """
    Claim the next task of the kind. Returns the task id, the document, the unit as numbered lines, and the keys of
    the declared systems, codebases and concepts, or says that no task remains.
    """
    assignment = AtlasService(atlas_dir, settings.atlas).claim_task(
        kind, Agent(kind="agent", name=agent, model=model), datetime.now(UTC)
    )
    if assignment is None:
        return ToolResult(content=f"No {kind} task remains.")
    return ToolResult(content=assignment_text(assignment))


class SubmissionTool(FunctionTool):
    """
    A submission whose arguments do not parse never reaches the function. This tool still answers with one short
    line per problem, and the refusal costs an attempt on the task when the task id parses.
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
        with borrow_server_settings() as settings:
            return await asyncio.to_thread(refuse_arguments, arguments, problems, settings)


def refuse_arguments(
    arguments: Mapping[str, object], problems: tuple[str, ...], settings: ServerSettings
) -> ToolResult:
    try:
        atlas_dir = TypeAdapter(AtlasDir).validate_python(arguments.get("atlas_dir"))
        task_id = TypeAdapter(TaskId).validate_python(arguments.get("task_id"))
    except PydanticValidationError:
        # The problems already name the bad atlas_dir or task_id, so no task can take the attempt.
        return refused(problems)
    return refusal_result(AtlasService(atlas_dir, settings.atlas).refuse(task_id, problems))


def atlas_submit_findings(
    atlas_dir: AtlasDir,
    task_id: SubmittedTaskId,
    findings: Annotated[
        list[Finding],
        Field(description="What the unit shows, one statement each. An empty list is valid when it shows nothing."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """
    Submit findings for a claimed task. Returns the count of accepted claims, or the problems to correct; for a
    review task, the claims that the findings did not reproduce, which then need judgments.
    """
    outcome = AtlasService(atlas_dir, settings.atlas).submit_findings(task_id, findings, datetime.now(UTC))
    match outcome:
        case Extracted(claims=claims):
            return ToolResult(content=f"Accepted {claims} claims. Task done.")
        case Reviewed(comparison=comparison):
            head = f"Upheld {len(comparison.upheld)} claims and added {len(comparison.new_claims)}."
            if not comparison.to_judge:
                return ToolResult(content=f"{head} Task done.")
            lines = (judging_line(claim) for claim in comparison.to_judge)
            return ToolResult(content="\n".join((f"{head} Judge each claim below:", *lines)))
        case Refusal() | WrongTask():
            return refusal_result(outcome)
        case _:
            assert_never(outcome)


def atlas_submit_judgments(
    atlas_dir: AtlasDir,
    task_id: SubmittedTaskId,
    judgments: Annotated[
        list[Judgment], Field(description="One judgment for each claim that atlas_submit_findings listed.")
    ],
    settings: ServerSettings = GetServerSettingsDep,
) -> ToolResult:
    """Submit one judgment for each listed claim of a review task. Returns the count of verdicts, or the problems."""
    outcome = AtlasService(atlas_dir, settings.atlas).submit_judgments(task_id, judgments, datetime.now(UTC))
    match outcome:
        case JudgmentsRecorded(verdicts=verdicts):
            return ToolResult(content=f"Recorded {verdicts} verdicts. Task done.")
        case Refusal() | WrongTask():
            return refusal_result(outcome)
        case _:
            assert_never(outcome)


ATLAS_BUILD_TOOLS: list[Tool] = [
    atlas_declare,
    atlas_import_catalog,
    atlas_add_sources,
    atlas_add_datasets,
    atlas_plan_reviews,
    atlas_progress,
    atlas_claim_task,
    SubmissionTool.from_function(atlas_submit_findings),
    SubmissionTool.from_function(atlas_submit_judgments),
]
