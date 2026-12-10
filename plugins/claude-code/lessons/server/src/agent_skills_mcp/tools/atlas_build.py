import asyncio
from collections import Counter
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, ClassVar, assert_never

from fastmcp.exceptions import ValidationError
from fastmcp.tools import Tool, ToolResult
from fastmcp.tools.function_tool import FunctionTool
from pydantic import AfterValidator, Field, PositiveInt, TypeAdapter
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Engine

from agent_skills_mcp.atlas.base import Text
from agent_skills_mcp.atlas.boundary import Accepted, Refused, validation_problems
from agent_skills_mcp.atlas.claims import Agent, Claim, Found, Inference, Person, Report, State
from agent_skills_mcp.atlas.declaration import ControlledStatement
from agent_skills_mcp.atlas.index import NamedDataset, document_parts
from agent_skills_mcp.atlas.inference import InferenceContext, InferredFinding, Writer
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
    Unplanned,
)
from agent_skills_mcp.atlas.matching import MatchAnswer, MatchJudgment
from agent_skills_mcp.atlas.open_names import OpenNameCount
from agent_skills_mcp.atlas.parts import FileContext
from agent_skills_mcp.atlas.plan import Batch, line_ranges, within_budget
from agent_skills_mcp.atlas.projects import project_exists
from agent_skills_mcp.atlas.readers import ReaderVersions
from agent_skills_mcp.atlas.refs import ConceptRef, HomeRef, SystemRef, key_of
from agent_skills_mcp.atlas.relink import LinkCandidate, LinkSearch
from agent_skills_mcp.atlas.render import bracketed, counted, describe, stops_text
from agent_skills_mcp.atlas.review import Judged, Judgment, judging_line, new_claim_line
from agent_skills_mcp.atlas.search import Stamp, ThingIndex, ThingKind, find_keys
from agent_skills_mcp.atlas.service import (
    Assignment,
    AtlasProgress,
    AtlasService,
    BuildReset,
    CatalogImported,
    DatasetsAdded,
    Extracted,
    FindingsHeld,
    FindingsRefused,
    JudgmentsRecorded,
    Planned,
    Refusal,
    Relinked,
    Reviewed,
    SetHeld,
    SourcesAdded,
    WrongTask,
)
from agent_skills_mcp.atlas.sources import SourceKind
from agent_skills_mcp.atlas.statements import NameKeptDeclaration, kind_notes, written_name_notes
from agent_skills_mcp.atlas.store import checkpoint, lockless_connection, unfinished_checkpoint_line
from agent_skills_mcp.atlas.submission import Finding
from agent_skills_mcp.atlas.tracking import read_tracked
from agent_skills_mcp.deps import (
    GetReaderDep,
    GetServerSettingsDep,
    GetStorePathDep,
    GetThingIndexDep,
    GetWriterDep,
    borrow_server_settings,
    borrow_thing_index,
    borrow_writer,
)
from agent_skills_mcp.models.atlas import (
    AgentName,
    FailedTaskId,
    GlobPattern,
    ModelName,
    ProjectId,
    SubmittedTaskId,
)
from agent_skills_mcp.models.base import AbsolutePath, Model, parse_slug
from agent_skills_mcp.models.names import Slug
from agent_skills_mcp.settings import AtlasSettings, ServerSettings
from agent_skills_mcp.text_tools import LenientTool, noted, plain_tool


def follow(index: ThingIndex | None, service: AtlasService) -> None:
    """Never fails the tool. No sync while a build runs; one rebuild, not waited for, when it ends."""
    if index is None or (service.before is None and not service.ended):
        return
    if service.build_running():
        index.pause_from_thread()
        return
    match service.before:
        case Stamp() as before if not service.ended:
            index.update_from_thread(before, frozenset(service.touched))
        case _:
            index.start_rebuild_from_thread()


def unknown_project(project: str | None, engine: Engine) -> ToolResult | None:
    """The refusal of a project id that the store does not know. None: the id is known, or none was given."""
    if project is None:
        return None
    with engine.connect() as connection:
        known = project_exists(connection, project)
    if known:
        return None
    return ToolResult(
        content=f"No project {project}. Call atlas_locate with your working directory and pass the id it returns.",
        is_error=True,
    )


def opened_service(project: str, writer: Engine, settings: AtlasSettings) -> AtlasService | ToolResult:
    refusal = unknown_project(project, writer)
    if refusal is not None:
        return refusal
    return AtlasService(writer, settings, project, ReaderVersions())


def problem_lines(problems: Sequence[str], limit: int) -> list[str]:
    more = [f"- ({counted(len(problems) - limit, 'more problem line')})"] if len(problems) > limit else []
    return [*(f"- {problem}" for problem in problems[:limit]), *more]


def refused(problems: Sequence[str], limit: int) -> ToolResult:
    return ToolResult(content="\n".join(("Refused:", *problem_lines(problems, limit))), is_error=True)


def wrong_task_text(wrong: WrongTask) -> str:
    match wrong.task:
        case None:
            return f"No task {wrong.lease}."
        case PendingTask():
            return f"Task {wrong.lease} is not claimed. Call atlas_claim_task."
        case ClaimedTask(kind=TaskKind.infer):
            return f"Task {wrong.lease} is an infer task. Call atlas_submit_inferences."
        case ClaimedTask():
            return f"Task {wrong.lease} waits for findings. Call atlas_submit_findings."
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


def refusal_result(
    outcome: Refusal | FindingsRefused | WrongTask | EndedLease, limit: int, notes: tuple[str, ...] = ()
) -> ToolResult:
    """`notes`: lines after the problems, such as a known kind close to the kind of an open element."""
    match outcome:
        case Refusal(problems=problems, attempts_left=0) | FindingsRefused(problems=problems, attempts_left=0):
            head = "Refused, and the task failed. Go to the next task."
        case Refusal(problems=problems, attempts_left=left):
            head = f"Refused. Correct each problem and submit again. Attempts left: {left}."
        case FindingsRefused(accepted=accepted, problems=problems, attempts_left=left, held=held):
            head = (
                f"Accepted {counted(accepted, 'finding')}, of which the atlas held {held} already, and refused the findings below. The task is still open: it "
                "is done "
                "when you submit again, with the corrected findings, or with an empty list when none is left. Submit "
                "a finding that you cannot correct as a gap or in an open form. Attempts left: "
                f"{left}."
            )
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
    return ToolResult(content="\n".join((head, *problem_lines(problems, limit), *notes)), is_error=True)


def dataset_line(dataset: NamedDataset) -> str:
    """A field is shown by its name only: its key is the dataset's path with the name added."""
    prefix = f"field:{dataset.key.removeprefix('dataset:')}/"
    names = ", ".join(field.removeprefix(prefix) for field in dataset.fields)
    return f"{dataset.key} fields {names}" if names else dataset.key


def connection_lines(assignment: Assignment) -> list[str]:
    """
    The system of the repo, which a statement that names no connection runs on, what each connection identifier
    in code reaches, and the parts of each system in use.
    """
    named = [item for item in assignment.connections if item.identifier]
    return [
        *(
            "system of the repo, which each statement that names no connection runs on, as the start of the key of "
            f"each dataset it reaches: {item.reaches}"
            for item in assignment.connections
            if not item.identifier
        ),
        *(
            (
                "connections, each an identifier in code and the start of the key of each dataset it reaches:",
                *(f"  {item.identifier} = {item.reaches}" for item in named),
            )
            if named
            else ()
        ),
        *(
            (
                "scopes, the parts of each system in use:",
                *(f"  {key}: {', '.join(scopes)}" for key, scopes in assignment.scopes),
            )
            if assignment.scopes
            else ()
        ),
    ]


def open_names_text(counts: Sequence[OpenNameCount], limit: int) -> tuple[str, ...]:
    """The most used names of open forms, at most `limit`, and the count of the others."""
    if not counts:
        return ()
    left_out = len(counts) - limit
    return (
        "open names held, most used first:",
        *(f"  {count.form} {count.name}: {count.claims} claims in force" for count in counts[:limit]),
        *((f"  {left_out} more open names: atlas_export_gaps lists them all",) if left_out > 0 else ()),
    )


def context_lines(context: FileContext | None) -> tuple[str, ...]:
    """What the source and the part of the file do, each where a description is held. It is no evidence."""
    if context is None:
        return ()
    lines = (
        *(() if context.description is None else (f"  the source {context.codebase}: {context.description}",)),
        *(
            ()
            if context.part is None or context.part.description is None
            else (f"  the part {context.part.key}: {context.part.description}",)
        ),
    )
    return ("context, what the source and the part of this file do (no evidence):", *lines) if lines else ()


def assignment_text(assignment: Assignment, limit: int) -> str:
    """`limit`: the most names of open forms that the text lists."""
    task = assignment.task
    unit = task.unit
    about = "" if task.about == unit.document else f" about {task.about}"
    return "\n".join(
        (
            *(
                (
                    f"You hold task {task.lease} already, since {task.leased.isoformat(timespec='seconds')}, so this "
                    "is that task again and no second task. Submit its findings before you claim the next task.",
                )
                if assignment.again
                else ()
            ),
            f"task {task.lease}: {unit.document}{about}",
            *context_lines(assignment.context),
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
            *connection_lines(assignment),
            *(
                (
                    "each field line needs an answer: a meaning of its field, or its line number in the argument "
                    "lines_without_concept of atlas_submit_findings",
                )
                if assignment.answers_each_field
                else ()
            ),
            *open_names_text(assignment.open_names, limit),
            *(() if assignment.inference is None else inference_lines(assignment.inference)),
        )
    )


def inference_lines(context: InferenceContext) -> tuple[str, ...]:
    """
    The claims in force that an inferred statement can rest on, each with its id; each process that writes the
    dataset with its access claims, so that what it reads shows; and where the trace stops.
    """

    def fact_line(found: Found) -> str:
        inferred = " (inferred)" if isinstance(found.claim.evidence, Inference) else ""
        return f"{found.claim.id} {describe(found.claim.statement)}{inferred}"

    def writer_lines(writer: Writer) -> tuple[str, ...]:
        return (
            f"{writer.process}{'' if writer.reads_other else ' (reads no other dataset)'}:",
            *(f"  {fact_line(found)}" for found in writer.accesses),
        )

    return (
        "claims in force about the dataset and its fields:",
        *map(fact_line, context.facts),
        "processes that write the dataset or its fields, each with its access claims in force:",
        *(line for writer in context.writers for line in writer_lines(writer)),
        *(() if context.writers else ("(none)",)),
        f"upstream trace stops at: {stops_text(context.trace_stops, context.own_tasks)}"
        if context.trace_stops
        else "upstream trace stops at: none; each dataset of the trace is fed",
    )


def progress_text(progress: AtlasProgress, limit: int) -> str:
    by_kind = {
        kind: ", ".join(f"{count.state} {count.count}" for count in progress.tasks.counts if count.kind is kind)
        for kind in TaskKind
    }
    claims = ", ".join(f"{state} {progress.claims[state]}" for state in State)
    failed = progress.tasks.failed
    failed_lines = (
        f"failed {task.kind} task {task.id} {task.unit.document} L{task.unit.first_line}-L{task.unit.last_line}"
        f"{' (one retry left)' if task.retryable else ''}: "
        + "; ".join(task.problems[:1])
        + (f" (and {counted(len(task.problems) - 1, 'more problem line')})" if len(task.problems) > 1 else "")
        for task in failed[:limit]
    )
    more = (f"({len(failed) - limit} more failed tasks)",) if len(failed) > limit else ()
    stuck = sum(not task.retryable for task in failed)
    requeue = (
        (f"atlas_requeue_failed can put {stuck} failed tasks with no retry left back in their batches",)
        if stuck
        else ()
    )
    return "\n".join(
        (
            *(f"{kind}: {text or 'none'}" for kind, text in by_kind.items()),
            f"claims: {claims}",
            *(f"open {batch.kind} batch {batch.batch}: {batch.open}" for batch in progress.tasks.batches),
            *(
                f"retry {batch.kind} batch {batch.batch} with the verifier: {batch.open}"
                for batch in progress.tasks.retry_batches
            ),
            *failed_lines,
            *more,
            *requeue,
        )
    )


def items_that_parse[T](items: object, adapter: TypeAdapter[T]) -> tuple[dict[int, T], int]:
    """
    The items of a list argument that parse on their own, by position, and the count of the others. The validation
    of the whole call already named their problems.
    """
    try:
        listed = TypeAdapter(list[object]).validate_python(items)
    except PydanticValidationError:
        return {}, 0
    parsed: dict[int, T] = {}
    for position, item in enumerate(listed):
        try:
            parsed[position] = adapter.validate_python(item)
        except PydanticValidationError:
            continue
    return parsed, len(listed) - len(parsed)


def dropped_text(dropped: int) -> str:
    if not dropped:
        return ""
    return (
        f"The attempts ran out, so {counted(dropped, 'refused finding')} {'was' if dropped == 1 else 'were'} dropped. "
    )


def findings_result(
    outcome: Extracted | Reviewed | FindingsRefused | Refusal | WrongTask | EndedLease,
    limit: int,
    notes: tuple[str, ...],
) -> ToolResult:
    """`notes`: lines after the result, such as a known kind close to the kind of an open element."""
    match outcome:
        case Extracted(claims=claims, held=held, dropped=dropped, notes=stored):
            accepted = (
                f"Accepted {counted(claims, 'new claim')} and {counted(held, 'finding')} that the atlas held already."
            )
            return ToolResult(content="\n".join((f"{accepted} {dropped_text(dropped)}Task done.", *stored, *notes)))
        case Reviewed(comparison=comparison, held=held, dropped=dropped, notes=stored):
            head = (
                f"{dropped_text(dropped)}Upheld {counted(len(comparison.upheld), 'claim')} and added "
                f"{len(comparison.new_claims)}. The atlas held {counted(held, 'finding')} of yours already."
            )
            if not comparison.to_judge:
                return ToolResult(content="\n".join((f"{head} Task done.", *stored, *notes)))
            new = (
                ("Your new claims:", *(new_claim_line(claim) for claim in comparison.new_claims))
                if comparison.new_claims
                else ()
            )
            return ToolResult(
                content="\n".join(
                    (
                        f"{head} Judge each claim below:",
                        *(judging_line(claim) for claim in comparison.to_judge),
                        *new,
                        *stored,
                        *notes,
                    )
                )
            )
        case FindingsRefused(notes=stored):
            return refusal_result(outcome, limit, (*stored, *notes))
        case Refusal() | WrongTask() | EndedLease():
            return refusal_result(outcome, limit)
        case _:
            assert_never(outcome)


def refuse_arguments(
    arguments: Mapping[str, object],
    problems: tuple[str, ...],
    settings: ServerSettings,
    writer: Engine,
    index: ThingIndex | None,
    *,
    inferences: bool,
) -> ToolResult:
    """
    Take the findings that parse of a submission whose arguments do not parse, and refuse the rest. `inferences`:
    the findings are inferred findings of an infer task.
    """
    limit = settings.atlas.listed_problems
    try:
        project = TypeAdapter(ProjectId).validate_python(arguments.get("project"))
        lease = TypeAdapter(LeaseId).validate_python(arguments.get("task_id"))
    except PydanticValidationError:
        return refused(problems, limit)
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    if inferences:
        inferred, unparsable = items_that_parse(arguments.get("findings"), TypeAdapter(InferredFinding))
        outcome = service.refuse_inferences(lease, problems, inferred, unparsable, datetime.now(UTC))
    else:
        parsed, unparsable = items_that_parse(arguments.get("findings"), TypeAdapter(Finding))
        lines, _ = items_that_parse(arguments.get("lines_without_concept"), TypeAdapter(PositiveInt))
        outcome = service.refuse(lease, problems, parsed, unparsable, datetime.now(UTC), tuple(lines.values()))
    follow(index, service)
    return findings_result(outcome, limit, ())


def argument_problems(error: ValidationError) -> tuple[str, ...]:
    """One short line per problem of arguments that do not parse."""
    match error.__cause__:
        case PydanticValidationError() as cause:
            return validation_problems(cause)
        case _:
            raise error


class SubmissionTool(FunctionTool):
    """
    A person's submission whose arguments do not parse never reaches the function. This tool still answers with one
    short line per problem and records nothing. A person's submission belongs to no task, so its refusal costs no
    attempt.
    """

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except ValidationError as error:
            problems = argument_problems(error)
        with borrow_server_settings() as settings:
            return refused(problems, settings.atlas.listed_problems)


def hold_arguments(
    arguments: Mapping[str, object],
    notes: tuple[str, ...],
    settings: ServerSettings,
    writer: Engine,
    index: ThingIndex | None,
) -> ToolResult:
    """
    The answer to a submission that gave an argument that the tool does not take, with content: the findings that
    parse are stored, and the task stays open unless a finding is refused (`AtlasService.hold`).
    """
    limit = settings.atlas.listed_problems
    try:
        call = HeldCall.model_validate({name: arguments[name] for name in ("project", "task_id") if name in arguments})
    except PydanticValidationError as error:
        return noted(refused(validation_problems(error), limit), notes)
    try:
        findings = TypeAdapter(list[object]).validate_python(arguments.get("findings", []))
    except PydanticValidationError as error:
        return noted(refused(validation_problems(error, ("findings",)), limit), notes)
    match opened_service(call.project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    parsed, unparsable = items_that_parse(findings, TypeAdapter(Finding))
    try:
        TypeAdapter(list[Finding]).validate_python(findings)
        unparsed: tuple[str, ...] = ()
    except PydanticValidationError as error:
        unparsed = validation_problems(error, ("findings",))
    outcome = service.hold(call.task_id, parsed, unparsed, unparsable, datetime.now(UTC))
    follow(index, service)
    match outcome:
        case FindingsHeld(accepted=accepted, held=held, notes=stored):
            return ToolResult(
                content="\n".join(
                    (
                        "The task is still open, and this call used no attempt. Accepted "
                        f"{counted(accepted, 'finding')}, of which the atlas held {held} already.",
                        *notes,
                        "Submit the statements of the ignored argument in findings, or submit an empty findings "
                        "list to end the task.",
                        *stored,
                    )
                )
            )
        case SetHeld() as held:
            return set_held_result(held, notes)
        case Extracted() | Reviewed() | FindingsRefused() | WrongTask() | EndedLease():
            return noted(findings_result(outcome, limit, ()), notes)
        case _:
            assert_never(outcome)


def hold_inferences(
    arguments: Mapping[str, object],
    notes: tuple[str, ...],
    settings: ServerSettings,
    writer: Engine,
    index: ThingIndex | None,
) -> ToolResult:
    """
    The answer to an inference submission that gave an argument that the tool does not take, with content: the call
    records nothing and the task stays open (`AtlasService.hold_inferences`).
    """
    limit = settings.atlas.listed_problems
    try:
        call = HeldCall.model_validate({name: arguments[name] for name in ("project", "task_id") if name in arguments})
    except PydanticValidationError as error:
        return noted(refused(validation_problems(error), limit), notes)
    match opened_service(call.project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    outcome = service.hold_inferences(call.task_id)
    follow(index, service)
    match outcome:
        case SetHeld() as held:
            return set_held_result(held, notes)
        case WrongTask() | EndedLease():
            return noted(findings_result(outcome, limit, ()), notes)
        case _:
            assert_never(outcome)


def set_held_result(held: SetHeld, notes: tuple[str, ...]) -> ToolResult:
    """The answer to a call that recorded nothing because its task takes one complete set."""
    match held.task:
        case JudgingTask():
            recorded = "No judgment was recorded: the judgments of a task are recorded as one complete set."
            submit = "Submit one judgment for each listed claim in judgments."
        case ClaimedTask():
            recorded = "No finding was recorded: the findings of an infer task are recorded as one complete set."
            submit = "Submit all findings in findings, or submit an empty findings list to end the task."
        case _ as unreachable:
            assert_never(unreachable)
    return ToolResult(
        content="\n".join((f"The task is still open, and this call used no attempt. {recorded}", *notes, submit))
    )


class HeldCall(Model):
    """The task of a submission whose answer `hold_arguments` gives."""

    project: ProjectId
    task_id: SubmittedTaskId


class WorkerSubmissionTool(LenientTool):
    """
    A worker's submission. An argument that the tool does not take and that holds a list or an object with content
    keeps the task open: the call costs no attempt, and the answer says what to submit. An extract or review task
    stores the findings that parse (`hold_arguments`). A judging or infer task takes one complete set, so the call
    records nothing (`hold_inferences`, `set_held_result`). A submission whose arguments do not parse never reaches the function; this tool still
    answers with one short line per problem. A call whose list is missing or is not a list fails before a finding is
    read, and costs no attempt. Any other refusal costs an attempt on the task when the call names a task id that
    parses.
    """

    takes_inferences: ClassVar[bool] = False
    """The findings are the inferred findings of an infer task."""

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        ignored = self.ignored(arguments)
        if not ignored.hold_content:
            return await super().run(arguments)
        hold = hold_inferences if self.takes_inferences else hold_arguments
        with borrow_server_settings() as settings, borrow_writer() as writer, borrow_thing_index() as index:
            return await asyncio.to_thread(hold, self.taken(arguments), ignored.notes, settings, writer, index)

    async def run_taken(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run_taken(arguments)
        except ValidationError as error:
            problems = argument_problems(error)
        lists = [name for name, kind in self.parameter_types().items() if kind == "array"]
        with borrow_server_settings() as settings, borrow_writer() as writer, borrow_thing_index() as index:
            for name in lists:
                match arguments.get(name):
                    case list():
                        continue
                    case _:
                        return refused(problems, settings.atlas.listed_problems)
            return await asyncio.to_thread(
                refuse_arguments,
                arguments,
                problems,
                settings,
                writer,
                index,
                inferences=self.takes_inferences,
            )


class InferenceSubmissionTool(WorkerSubmissionTool):
    """A submission of inferred findings, refused per finding as the other submissions are."""

    takes_inferences: ClassVar[bool] = True


class Declarer(Model):
    """The arguments of a declaration besides its statements."""

    project: ProjectId
    origin: Text
    content: Text
    agent: AgentName
    model: ModelName


def declared_notes(claims: Sequence[Claim], held: Mapping[str, AbstractSet[str]]) -> tuple[str, ...]:
    """The notes on open kinds close to a known kind and on keys that hold another written name."""
    statements = [claim.statement for claim in claims]
    return (*kind_notes(statements), *written_name_notes(statements, held))


def declared_result(
    declarer: Declarer,
    statements: Mapping[int, ControlledStatement],
    unparsed: tuple[str, ...],
    settings: ServerSettings,
    writer: Engine,
    index: ThingIndex | None,
) -> ToolResult:
    """Record the statements that parse. `unparsed`: the problems of the statements that do not."""
    match opened_service(declarer.project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    held = service.written_names(
        sorted(
            {key_of(statement.ref) for statement in statements.values() if isinstance(statement, NameKeptDeclaration)}
        )
    )
    result = service.declare(
        statements,
        Report(kind="report", origin=declarer.origin, content=declarer.content),
        Agent(kind="agent", name=declarer.agent, model=declarer.model),
        datetime.now(UTC),
    )
    follow(index, service)
    limit = settings.atlas.listed_problems
    match result:
        case Accepted(claims=claims, problems=problems) if unparsed or problems:
            head = (
                f"Recorded {len(claims)} claims and refused the statements below. Declare again only the refused "
                "statements, corrected."
            )
            notes = declared_notes(claims, held)
            return ToolResult(
                content="\n".join((head, *problem_lines((*unparsed, *problems), limit), *notes)), is_error=True
            )
        case Accepted(claims=claims):
            notes = declared_notes(claims, held)
            return ToolResult(content="\n".join((f"Recorded {len(claims)} claims.", *notes)))
        case Refused(problems=problems):
            return refused((*unparsed, *problems), limit)
        case _:
            assert_never(result)


def declare_what_parses(
    arguments: Mapping[str, object],
    problems: tuple[str, ...],
    settings: ServerSettings,
    writer: Engine,
    index: ThingIndex | None,
) -> ToolResult:
    """Record each statement that parses when the other arguments parse, and list the problems of the others."""
    try:
        declarer = Declarer.model_validate({name: arguments.get(name) for name in Declarer.model_fields})
    except PydanticValidationError:
        return refused(problems, settings.atlas.listed_problems)
    parsed, _ = items_that_parse(arguments.get("statements"), TypeAdapter[ControlledStatement](ControlledStatement))
    if not parsed:
        return refused(problems, settings.atlas.listed_problems)
    return declared_result(declarer, parsed, problems, settings, writer, index)


class DeclarationTool(FunctionTool):
    """
    A declaration whose statements do not all parse never reaches the function. This tool still records each
    statement that parses, and answers with one short line per problem of the others.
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
        with borrow_server_settings() as settings, borrow_writer() as writer, borrow_thing_index() as index:
            return await asyncio.to_thread(declare_what_parses, arguments, problems, settings, writer, index)


@DeclarationTool.from_function
def atlas_declare(
    project: ProjectId,
    statements: Annotated[
        list[ControlledStatement],
        Field(min_length=1, description="Declarations and the other statements that the tool description lists."),
    ],
    origin: Annotated[Text, Field(description="Who stated them, such as the user or a document.")],
    content: Annotated[Text, Field(description="What they stated, in their own words.")],
    agent: AgentName,
    model: ModelName,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Record statements that a person made: systems, codebases, concepts, glossaries, categories, classifications
    and other declarations, names, descriptions, concept relations, concept glossaries and categories,
    abbreviations, usages, rule scopes, system kinds, owners, keys, indexes, classification assignments and merges: a `same_as` merges one element into another of its kind, and a lookup by either key answers for the kept one. A concept is in its project's default glossary unless stated; its categories must be in its
    glossary. Write each thing as its key, as the tools print it; in a name, write '%' as %25 and '/' as %2F.
    Records each statement that parses. Returns the count of recorded claims and the problems of the others.
    """
    declarer = Declarer(project=project, origin=origin, content=content, agent=agent, model=model)
    return declared_result(declarer, dict(enumerate(statements)), (), settings, writer, index)


@plain_tool
def atlas_import_catalog(
    project: ProjectId,
    rows_file: Annotated[AbsolutePath, Field(description="Absolute path of the rows file of one system.")],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Import the catalog metadata of one declared system from a rows file: JSON Lines, one object per line, whose
    `kind` is `system` (system, system_kind, owner, at least one of them), `dataset` (system, path, optional
    description, definition, the SQL of a view, and owner), `field` (system, path of its dataset, field, optional
    data_type, nullable (false for NOT NULL), default_value and description), `primary_key` (system, path, fields), `foreign_key` (system, path, fields,
    target_path, target_fields, optional name), `index` (system, path, name, fields, unique) or `routine` (system,
    path, optional description and definition, its source). Fields are column names in key order. `system` is the system's bare name, `path` lists the names from the system down to the
    dataset or routine, such as database, schema and table, and an empty text must be null.
    A new import of the system makes the claims of the earlier one stale where they differ. The file is deleted
    after a successful import.
    Returns the counts of new claims, definitions and definitions gone since the last import, or the bad lines.
    """
    match opened_service(project, writer, settings.atlas):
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
    follow(index, service)
    match result:
        case CatalogImported(claims=claims, definitions=definitions, gone=gone):
            rows_file.unlink(missing_ok=True)
            return ToolResult(
                content=f"Imported {claims} new claims and {definitions} definitions. {gone} definitions are gone. "
                f"Call atlas_map, then atlas_plan."
            )
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_add_sources(
    project: ProjectId,
    home: Annotated[HomeRef, Field(description="The key of a declared system or codebase, such as codebase:etl.")],
    root: Annotated[AbsolutePath, Field(description="Absolute path of the directory that holds its files.")],
    patterns: Annotated[
        list[GlobPattern],
        Field(min_length=1, description="Glob patterns relative to the root, such as **/*.sql."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Read the text files below the root that match a pattern. Call it again after files change: the claims on a
    changed file become stale, and so do the claims on a file that an earlier call found with one of the same
    patterns and that is gone. Returns the counts of files, of skipped files that are not text, and of gone files.
    """
    match opened_service(project, writer, settings.atlas):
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
    follow(index, service)
    match result:
        case SourcesAdded(files=files, not_text=not_text, gone=gone):
            return ToolResult(
                content=f"Read {files} files and skipped {not_text} that are not text. {gone} files are gone. "
                f"Call atlas_map, then atlas_plan."
            )
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_add_datasets(
    project: ProjectId,
    system: Annotated[SystemRef, Field(description="The key of a declared system, such as system:shop.")],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Render what the atlas knows of each dataset of the system: its names and descriptions, the processes that
    write it, its sources, the rules in force and its fields. The claims on an earlier rendering that differs
    become stale. Returns the counts of datasets and of datasets gone since the last call.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.add_datasets(system, datetime.now(UTC))
    follow(index, service)
    match result:
        case DatasetsAdded(datasets=datasets, gone=gone):
            return ToolResult(
                content=f"Rendered {datasets} datasets. {gone} datasets are gone. To extract the renderings, call "
                "atlas_map, then atlas_plan. In the infer step, call atlas_plan_inference."
            )
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_infer(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    State each join that the names of fields, the indexes and the primary keys in force show, without a model: a
    field whose name equals, or ends with the words of, the name of the single field of the primary key of another
    dataset of its system joins that key many to one. A field that is the single field of an index whose name
    starts with the word FK joins the single-field primary key of the other dataset of its system whose name its
    own name holds, the one with the most name words, when one alone has the most; unless a join or foreign key in
    force that a source states, or a join of a key name, holds the field on its referring side, or a source states
    a join or foreign key on that pair of fields in either order. A join is stated only when both data types,
    where the inference knows them, are of one family. Then a field that no join holds on its many side takes the
    join that the fields of its name and data type in two or more other datasets of its system take, when they all
    join one field. Then states a merge of two concepts of one glossary whose declared names are equal in key form,
    of two persons whose declared names are equal when case folded, without punctuation and with each run of blanks
    as one blank, and of an open element named table, view, column or
    schema into the dataset, field or namespace whose key path its name writes; never a merge that was rejected.
    Each such join or merge cites the claims that it rests on. One that an earlier call stated and that no longer
    follows leaves force. An inferred gap of a missing derivation leaves force when its subject is no
    longer where a trace stops. Then states each system, namespace or dataset on the key path of a declared element
    in force that no claim in force declares. Returns the counts and those containers.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.infer(datetime.now(UTC))
    follow(index, service)
    stated = (
        f"Stated {counted(len(result.containers), 'container')} that no claim declared: {', '.join(result.containers)}. "
        if result.containers
        else ""
    )
    return ToolResult(
        content=f"Stated {result.joins.added} new inferred joins. {result.joins.restated} earlier ones still follow "
        f"and {result.joins.withdrawn} no longer follow. Stated {result.merges.added} new merges by exact rules. "
        f"{result.merges.restated} earlier ones still follow and {result.merges.withdrawn} no longer follow. "
        f"{result.gaps_withdrawn} inferred gaps no longer follow. "
        f"{stated}Before the reasoners, call atlas_add_datasets for each system, then atlas_plan_inference. After "
        "the reasoners, call atlas_infer again until it states nothing new."
    )


def link_candidate_lines(candidate: LinkCandidate) -> list[str]:
    return [
        f"{candidate.document} | about {candidate.about} | {candidate.units} units | {'; '.join(candidate.reasons)}",
        *(f"  {number}: {line.strip()[:160]}" for number, line in candidate.lines),
    ]


def link_search_lines(search: LinkSearch, listed: int, *, meaning: bool) -> list[str]:
    shown = search.candidates[:listed]
    cut = len(search.candidates) - len(shown)
    return [
        *(line for candidate in shown for line in link_candidate_lines(candidate)),
        *([f"({cut} more documents cut.)"] if cut else []),
        *(
            []
            if search.candidates
            else ["No extracted document names the concept or holds a dataset or field that matches it."]
        ),
        *(
            f"Not extracted: {path}. Add it to its repo's files; the next build extracts it."
            for path in search.not_extracted
        ),
        f"Searched {search.searched} extracted documents for: {'; '.join(search.texts) or 'no name'}.",
        *([] if meaning else ["Search by meaning was not available."]),
    ]


@plain_tool
async def atlas_concept_links(
    project: ProjectId,
    concept: Annotated[ConceptRef, Field(description="The key of a declared concept, such as concept:churn.")],
    named: Annotated[
        list[str] | None,
        Field(
            description="Files or folders the user says hold the concept, as paths relative to a repo, such as "
            "etl/churn.sql or etl/. Their documents come first. Leave out when the user named none."
        ),
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    List the processed documents that a concept may relate to, such as one added or changed after a build or one
    the user says the atlas missed: files and dataset renderings with done extract units that the user named,
    whose lines name the concept, or whose dataset or fields a search by name, description or meaning matched.
    Costs no model. Returns per document `document | about | units | reasons` and a few matching lines, then the
    named paths that are not extracted yet and where the search looked. Pass the documents that relate to
    atlas_relink.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match await asyncio.to_thread(service.concept_texts, concept):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case tuple() as texts:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    kinds = [ThingKind.dataset, ThingKind.field]
    found = [await find_keys(writer, index, text, kinds, settings.atlas.listed_matches) for text in texts]
    keys = list(dict.fromkeys(key for each in found for key in (*each.substring, *each.meaning)))
    match await asyncio.to_thread(service.link_candidates, concept, keys, named or []):
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case LinkSearch() as search:
            meaning = all(each.available for each in found)
            return ToolResult(
                content="\n".join(link_search_lines(search, settings.atlas.listed_matches, meaning=meaning))
            )
        case _ as unreachable:
            assert_never(unreachable)


@plain_tool
def atlas_relink(
    project: ProjectId,
    concept: Annotated[ConceptRef, Field(description="The key of a declared concept, such as concept:churn.")],
    documents: Annotated[
        list[str],
        Field(min_length=1, description="Documents from atlas_concept_links that relate to the concept."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Extract the done units of the documents again, so that the concept added or changed after they were extracted
    is related to them. Only the units of the documents wait again, in one batch named after the concept key; their
    reviews can be planned again. Other documents are not touched. Returns the batch and the counts.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match service.relink(concept, documents):
        case Relinked(batch=batch, documents=count, units=units, lines=lines):
            return ToolResult(
                content=f"Opened {units} extract units ({lines} lines) of {count} documents in batch {batch}. "
                f"Run extractors on batch {batch}, then atlas_plan_reviews and verifiers."
            )
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _ as unreachable:
            assert_never(unreachable)


def budget_line(unplanned: Sequence[Unplanned], budget: int) -> str:
    """The line that `atlas_map` puts after the documents of one run: their lines, and the documents that wait."""
    count = within_budget(unplanned, budget)
    within_lines = sum(len(found.waiting) for found in unplanned[:count])
    line = f"budget: {budget} lines for one run. The {count} documents above hold {within_lines} lines."
    over = unplanned[count:]
    if over:
        over_lines = sum(len(found.waiting) for found in over)
        line += f" {len(over)} more documents with {over_lines} lines are over the budget and wait for the next run:"
    return line


@plain_tool
def atlas_map(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    reader: Engine = GetReaderDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    List the documents that wait for a plan, one per line: document, line count and the thing it is about. A
    document that is planned in part also lists its waiting lines. A file of a tracked repo names its part. Refused
    while a tracked repo or source has sources that atlas_read_tracked has not read. The documents come in the order
    of their oldest reading, so a document that an earlier run left out comes first. With a budget, a budget line
    follows the documents that one run holds, and the documents after it wait for the next run.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    unread = service.unread_sources()
    if unread:
        return refused(unread, settings.atlas.listed_problems)
    unplanned = service.unplanned()
    if not unplanned:
        return ToolResult(content="No document waits for a plan.")
    with lockless_connection(store) as connection:
        repos = [item.key for item in read_tracked(connection, service.project) if item.kind == SourceKind.code]
    with reader.begin() as connection:
        parts = document_parts(connection, [found.document for found in unplanned], repos)

    def part_text(document: str) -> str:
        if document not in parts:
            return ""
        part = parts[document]
        return ", in no part" if part is None else f", part {part}"

    listed = [
        f"{found.document} {len(found.lines)} lines about {found.about}"
        + (f", waiting lines {line_ranges(found.waiting)}" if found.planned else "")
        + part_text(found.document)
        for found in unplanned
    ]
    budget = settings.atlas.run_budget_lines
    if budget is None:
        return ToolResult(content="\n".join(listed))
    count = within_budget(unplanned, budget)
    return ToolResult(content="\n".join([*listed[:count], budget_line(unplanned, budget), *listed[count:]]))


@plain_tool
def atlas_plan(
    project: ProjectId,
    batches: Annotated[
        list[Batch],
        Field(
            min_length=1,
            description="Named batches of line slices. One agent works one batch, slice by slice, in order.",
        ),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Plan extract tasks from your batches. Put files that depend on each other in one batch. A batch holds the files
    of one part. Refused while a waiting file of a tracked repo belongs to no part. A document you name
    must be in atlas_map, and its slices must cover each waiting non-blank line once and no planned line. A document you leave out waits for a
    later plan. A batch name with open tasks is refused. Refused while a tracked repo or source has sources that
    atlas_read_tracked has not read: read them first. With a budget (setting `atlas.run_budget_lines`), one call
    plans the whole run and holds at most the budget in lines, or one document; a second call is refused while its
    extract tasks are open. A document over the budget waits for the next run. Returns the counts of tasks and
    batches, or the problems.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.plan(batches)
    match result:
        case Planned(tasks=tasks, batches=count):
            return ToolResult(content=f"Planned {tasks} extract tasks in {count} batches.")
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_plan_reviews(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Plan a review task for each unit whose lines unverified claims of agents or people cite. A unit is reviewed
    once, so the claims that its verifier adds stay unverified. Returns the count of new tasks.
    """
    match opened_service(project, writer, settings.atlas):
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
def atlas_plan_inference(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Plan an infer task for each dataset rendering that has none at its latest revision. The datasets of one
    namespace, or of one system outside namespaces, form one batch, named after it. Returns the counts.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    planned = service.plan_inference()
    return ToolResult(
        content=f"Planned {planned.tasks} infer tasks in {planned.batches} batches. Run an atlas-reasoner for each "
        "open infer batch that atlas_progress lists."
    )


@InferenceSubmissionTool.from_function
def atlas_submit_inferences(
    project: ProjectId,
    task_id: SubmittedTaskId,
    findings: Annotated[
        list[InferredFinding],
        Field(description="Each statement that the claims in force show, with the ids of those claims."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Submit the inferences of a claimed infer task. A finding that names a claim that the atlas does not hold, or
    holds out of force, is refused with the claim it names. Returns the accepted count and the problems.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    outcome = service.submit_inferences(task_id, findings, datetime.now(UTC))
    follow(index, service)
    return findings_result(outcome, settings.atlas.listed_problems, ())


@plain_tool
def atlas_progress(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    store: Path = GetStorePathDep,
) -> ToolResult:
    """
    Return the task counts by kind and state, the open batches, the batches whose failed extract tasks the
    verifier can retry, the failed tasks with their last problems, and claim counts by state. With no open task,
    the run has ended: truncates the write-ahead log of the store, and says so when another connection held it.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    text = progress_text(service.progress(), settings.atlas.listed_problems)
    if service.build_running() or checkpoint(store):
        return ToolResult(content=text)
    return ToolResult(content="\n".join((text, unfinished_checkpoint_line(store))))


@plain_tool
def atlas_claim_task(
    project: ProjectId,
    kind: TaskKind,
    batch: Annotated[str, Field(min_length=1, description="The batch the planner gave you.")],
    agent: AgentName,
    model: ModelName,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Claim the next task of the kind in your batch. You never get the review of a unit that you extracted. An
    extract task that another agent failed comes back to you once, with fresh attempts. Returns the task id,
    the document and the thing it is about, the unit as numbered lines, and the declared things that findings may
    mention: a line of keys (the systems, codebases and the concepts that the unit names, or every concept for a
    dataset rendering), then each other dataset that the unit names with the names of its fields there and the
    rules in force for it. Then the system of the unit's repo, if set, which a statement that names no connection
    runs on, the mapped connections, each an identifier that code uses for a connection and the start of the key
    of each dataset it reaches, and the parts of each system in use. An infer task then lists the claims in force
    about the dataset and its fields, each with its id and `(inferred)` for an inferred one; each process that
    writes the dataset or a field of it, with each of its access claims and `(reads no other dataset)` when none
    reads a dataset or field other than the dataset of the task and its fields; and the datasets where the
    dataset's upstream trace stops, each with the declared fields that no derivation gives when a derivation gives
    some, or `none` when each dataset of the trace is fed. The list, the writers and the stops leave out what
    earlier infer tasks of the dataset stated, unless a person upheld it: state the dataset anew. An extract task of
    a dataset rendering says that each field line needs an answer. Or says that your batch is done.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    assignment = service.claim_task(kind, batch, Agent(kind="agent", name=agent, model=model), datetime.now(UTC))
    if assignment is None:
        return ToolResult(content=f"Batch {batch} has no {kind} task left. Stop.")
    return ToolResult(content=assignment_text(assignment, settings.atlas.listed_open_names))


@WorkerSubmissionTool.from_function
def atlas_submit_findings(
    project: ProjectId,
    task_id: SubmittedTaskId,
    findings: list[Finding],
    lines_without_concept: Annotated[
        list[PositiveInt] | None,
        Field(
            description="Extract task of a dataset rendering: each field line whose field stores no declared concept."
        ),
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Submit findings for a claimed task. Returns the accepted count and the problems of refused findings. For a
    review task with none refused, also the claims to judge and the ids of your new claims.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    outcome = service.submit_findings(task_id, findings, datetime.now(UTC), tuple(lines_without_concept or ()))
    follow(index, service)
    return findings_result(
        outcome, settings.atlas.listed_problems, kind_notes(finding.statement for finding in findings)
    )


@WorkerSubmissionTool.from_function
def atlas_submit_judgments(
    project: ProjectId,
    task_id: SubmittedTaskId,
    judgments: Annotated[
        list[Judgment], Field(description="One judgment for each claim that atlas_submit_findings listed.")
    ],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Submit one judgment for each listed claim of a review task. Returns the count of verdicts, or the problems.
    Refused if your lease ended and another worker claimed the task.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    outcome = service.submit_judgments(task_id, judgments, datetime.now(UTC))
    follow(index, service)
    match outcome:
        case JudgmentsRecorded(verdicts=verdicts):
            return ToolResult(content=f"Recorded {verdicts} verdicts. Task done.")
        case Refusal() | WrongTask() | EndedLease():
            return refusal_result(outcome, settings.atlas.listed_problems)
        case _:
            assert_never(outcome)


@SubmissionTool.from_function
def atlas_record_verdicts(
    project: ProjectId,
    judgments: Annotated[list[Judgment], Field(min_length=1, description="One judgment for each decided claim.")],
    person: Annotated[
        Slug,
        AfterValidator(parse_slug),
        Field(description="The bare name of the person who decided, such as jane-doe."),
    ],
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Record a person's decisions on claims of the atlas, such as contested ones. Any claim id is accepted, and a
    replacement may be any claim of the atlas. Returns the count of verdicts, or the problems.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.record_verdicts(judgments, Person(kind="person", name=person), datetime.now(UTC))
    follow(index, service)
    match result:
        case Judged(verdicts=verdicts):
            return ToolResult(content=f"Recorded {len(verdicts)} verdicts.")
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@SubmissionTool.from_function
def atlas_submit_matches(
    project: ProjectId,
    judgments: Annotated[
        list[MatchJudgment],
        Field(min_length=1, description="One judgment for each pair of declared concepts, each pair once."),
    ],
    agent: AgentName,
    model: ModelName,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Record how pairs of declared concepts relate. A judgment names two declared concepts and answers same (one
    concept under two names, which merges them), narrower (subject is a kind of other), broader (other is a kind of
    subject), related (linked otherwise), attribute (subject is a property of other) or distinct (not one concept).
    Each judgment becomes a claim that rests on the declaration of each concept and leaves force with it. A pair
    that a relation in force links already, or that has an undefined concept, is refused. A person can reject a
    judgment with atlas_record_verdicts, and a judgment that a person rejected is refused.
    Returns the counts by answer, or the problems.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    result = service.record_matches(judgments, Agent(kind="agent", name=agent, model=model), datetime.now(UTC))
    follow(index, service)
    match result:
        case Accepted():
            counts = Counter(judgment.answer for judgment in judgments)
            answers = ", ".join(f"{counts[answer]} {answer}" for answer in MatchAnswer if counts[answer])
            merged = [
                f"merged: {key_of(judgment.subject)} and {key_of(judgment.other)} are one concept"
                for judgment in judgments
                if judgment.answer is MatchAnswer.same
            ]
            return ToolResult(content="\n".join((f"Recorded {len(judgments)} judgments: {answers}", *merged)))
        case Refused(problems=problems):
            return refused(problems, settings.atlas.listed_problems)
        case _:
            assert_never(result)


@plain_tool
def atlas_requeue_failed(
    project: ProjectId,
    tasks: Annotated[
        list[FailedTaskId] | None,
        Field(description="Only these failed tasks. Left out: every failed task of what this project tracks."),
    ] = None,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
) -> ToolResult:
    """
    Only when the person asks to retry failed tasks, or agrees to it. Puts failed tasks back in their batches as
    open tasks, with fresh attempts and the verifier's retry. Keeps every claim, every done task and the record of
    each refused submission, which the refusal table holds. Returns the count.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    count = service.requeue_failed(tasks or ())
    return ToolResult(
        content=f"Requeued {count} failed tasks. Call atlas_progress, then run workers for the open batches."
    )


@plain_tool
def atlas_reset(
    project: ProjectId,
    settings: ServerSettings = GetServerSettingsDep,
    writer: Engine = GetWriterDep,
    index: ThingIndex | None = GetThingIndexDep,
) -> ToolResult:
    """
    Only when the person asks to reset or clear a build, and no worker runs. Deletes every task on the documents of
    what this project tracks (relink batches and pending reviews too), the claims that workers extracted from
    passages with their verdicts, the verdicts of workers on other claims, and the stored file summaries of the
    tracked repos. Keeps what is tracked, the files read, catalog imports, concepts and other declarations of
    people. Every document of those tasks waits for a plan again. Cannot be undone. Returns the counts.
    """
    match opened_service(project, writer, settings.atlas):
        case ToolResult() as refusal:
            return refusal
        case AtlasService() as service:
            pass
        case _ as unreachable:
            assert_never(unreachable)
    match service.reset_build():
        case BuildReset(tasks=tasks, claims=claims, verdicts=verdicts, summaries=summaries):
            follow(index, service)
            return ToolResult(
                content=f"Deleted {tasks} tasks, {claims} claims, {verdicts} verdicts and {summaries} file summaries. "
                "Call atlas_map, then atlas_plan."
            )
        case _ as unreachable:
            assert_never(unreachable)


ATLAS_BUILD_TOOLS: list[Tool] = [
    atlas_declare,
    atlas_import_catalog,
    atlas_add_sources,
    atlas_add_datasets,
    atlas_infer,
    atlas_concept_links,
    atlas_relink,
    atlas_map,
    atlas_plan,
    atlas_plan_reviews,
    atlas_plan_inference,
    atlas_progress,
    atlas_claim_task,
    atlas_submit_findings,
    atlas_submit_judgments,
    atlas_submit_inferences,
    atlas_record_verdicts,
    atlas_submit_matches,
    atlas_requeue_failed,
    atlas_reset,
]
