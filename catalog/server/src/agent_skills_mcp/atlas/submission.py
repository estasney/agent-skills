import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated, Self, assert_never

from pydantic import AwareDatetime, Field, JsonValue, PositiveInt, TypeAdapter, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, Text
from agent_skills_mcp.atlas.claims import Agent, Claim, Passage, quote_occurs
from agent_skills_mcp.atlas.glossary import GlossaryGrounding, glossary_problems
from agent_skills_mcp.atlas.refs import (
    CategoryRef,
    ClassificationRef,
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    GlossaryRef,
    NamespaceRef,
    OpenRef,
    PartRef,
    PersonRef,
    ProcessRef,
    Ref,
    RuleRef,
    SystemRef,
    key_of,
    known_kind_hint,
    stored_ref,
)
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyStatement,
    CategoryDeclaration,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    DatasetDeclaration,
    DatasetIndex,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Formula,
    Gap,
    GlossaryDeclaration,
    KindOfSystem,
    Meaning,
    Name,
    NamespaceDeclaration,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
    Usage,
    comparison_key,
    declared_by,
    declared_on_path,
    mentioned_by,
    undeclared,
    undeclared_home_words,
    with_refs_renamed,
)
from agent_skills_mcp.atlas.units import SourceUnit

# An agent cannot state an authority or a merge, and cannot declare a codebase of another project.
type ExtractedStatement = Annotated[
    SystemDeclaration
    | CodebaseDeclaration
    | NamespaceDeclaration
    | DatasetDeclaration
    | FieldDeclaration
    | ProcessDeclaration
    | RuleDeclaration
    | ConceptDeclaration
    | GlossaryDeclaration
    | CategoryDeclaration
    | ClassificationDeclaration
    | PersonDeclaration
    | Name
    | Description
    | Derivation
    | Access
    | Meaning
    | ConceptRelation
    | ConceptGlossary
    | ConceptCategory
    | Abbreviation
    | Usage
    | KindOfSystem
    | Owner
    | PersonRole
    | PrimaryKey
    | ForeignKey
    | DatasetIndex
    | ClassificationAssignment
    | Relationship
    | RuleScope
    | Formula
    | Gap
    | OpenDeclaration
    | OpenFieldValue
    | OpenRelation,
    Field(discriminator="kind"),
]


class Finding(AtlasRecord):
    statement: ExtractedStatement
    first_line: PositiveInt
    last_line: PositiveInt
    quote: Text
    connections: tuple[Text, ...] = ()
    speaker: Text | None = None
    """The label of the person who says the quoted lines of a transcript, as the transcript writes it."""

    @model_validator(mode="before")
    @classmethod
    def is_an_object(cls, value: object) -> object:
        match value:
            case str() | int() | float() | list() | None:
                raise ValueError(
                    "must be a finding: an object with a statement, the first_line and last_line of the passage that "
                    "states it, and the quote of those lines"
                )
            case _:
                return value

    @model_validator(mode="before")
    @classmethod
    def states_no_authority_or_merge(cls, value: object) -> object:
        """A finding cannot state the authority of a person or a merge of two keys."""
        match value:
            case {"statement": {"kind": "authority"}}:
                raise ValueError("a finding cannot state an authority: only the user states the authority of a person")
            case {"statement": {"kind": "same_as"}}:
                raise ValueError("a finding cannot state a same_as merge: a reader does not merge two keys")
            case _:
                return value

    @model_validator(mode="after")
    def check_line_order(self) -> Self:
        if self.last_line < self.first_line:
            raise ValueError("last_line must not be before first_line")
        return self


class Extraction(AtlasRecord):
    """What one unit of source shows."""

    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class RuleExpression:
    """Rule and expression."""

    rule: str
    expression: str | None


@dataclass(frozen=True)
class Problem:
    """A problem of the findings at `positions`."""

    positions: tuple[int, ...]
    text: str

    @property
    def line(self) -> str:
        return f"{', '.join(f'findings.{position}' for position in self.positions)}: {self.text}"


@dataclass(frozen=True)
class Checked:
    """Claims of the accepted findings, and the problems of the refused ones."""

    claims: tuple[Claim, ...]
    refused: tuple[int, ...]
    problems: tuple[str, ...]
    connections: tuple[tuple[str, ...], ...] = ()
    """For each claim, the connection identifiers that its finding named."""
    speakers: tuple[str | None, ...] = ()
    """For each claim, the speaker label that its finding named, if it named one."""
    notes: tuple[str, ...] = ()
    """What the boundary changed in the findings, such as the key that it stored."""


@dataclass(frozen=True)
class DatasetFlow:
    """Source to target dataset."""

    source: DatasetRef
    target: DatasetRef


@dataclass(frozen=True)
class Standing:
    """
    The claims of the document that a finding can repeat. A finding that repeats a claim out of force adds no claim
    and stays out of force, so it declares nothing to the other findings.
    """

    in_force: AbstractSet[str]
    """The comparison key of each statement that a claim in force of the document states."""
    out_of_force: Mapping[str, str]
    """By comparison key, the cause of each statement that the document holds only out of force."""
    out_of_force_ids: Mapping[ClaimId, str]
    """By claim id, the cause of each claim of the document out of force."""

    def lapse(self, claim: Claim) -> str | None:
        """Why the claim of a finding stays out of force, in words. None: it is or stands for a claim in force."""
        key = comparison_key(claim.statement)
        if key in self.in_force:
            return None
        return self.out_of_force_ids.get(claim.id) or self.out_of_force.get(key)


@dataclass(frozen=True)
class Transcript:
    """The stored text of the transcript revision of a unit, one entry for each line from line 1."""

    lines: tuple[str, ...]


@dataclass(frozen=True)
class Grounding:
    """Atlas facts an extraction must agree with."""

    declared: AbstractSet[str]
    required_rules: Mapping[str, Sequence[RuleExpression]]
    """Required rules on each source of `dataset_flows`, by source key."""
    rules_in_scope: Mapping[str, Sequence[RuleExpression]]
    """Rules in force on each dataset of `rule_comparison_datasets`."""
    held_scopes: Sequence[RuleScope]
    """Held scopes on the targets of `dataset_flows`."""
    glossaries: GlossaryGrounding
    """Category parents, and the glossaries of the concepts that the findings name."""
    repo_system: SystemRef | None
    """The system that the statements of the unit's repo run on when they name no connection. None: not mapped."""
    standing: Standing
    """What the document holds of the statements that the findings repeat."""
    codebases_of_others: AbstractSet[str]
    """The key of each codebase that another project declared. A finding cannot declare one."""
    transcript: Transcript | None
    """The text of the unit's revision when its source kind is transcript. None: no finding can name a speaker."""
    rendering: bool
    """The source kind of the unit's revision is rendering: the unit is the atlas's own text about one dataset."""


def rendering_meanings(findings: Mapping[int, Finding]) -> tuple[Mapping[int, Finding], tuple[str, ...]]:
    """
    The findings of a rendering of a dataset that count. The rendering is the atlas's own text, so it gives only
    meanings: each other finding repeats a claim that the atlas holds. Such a finding is left out without a problem,
    and one note says how many were left out.
    """
    meanings: dict[int, Finding] = {}
    for position, finding in findings.items():
        match finding.statement:
            case Meaning():
                meanings[position] = finding
            case _:
                continue
    left_out = len(findings) - len(meanings)
    if not left_out:
        return findings, ()
    return meanings, (
        f"note: {left_out} findings were left out, because a rendering of a dataset gives only meanings: the atlas "
        "holds each other claim that it shows.",
    )


@dataclass(frozen=True)
class RenderedFields:
    """The field lines of the unit of an extract task of a dataset rendering."""

    lines: Mapping[int, str]
    """By line number, the key of the field that the line renders."""
    meant: AbstractSet[str]
    """The keys of the fields of `lines` that a meaning claim in force has as its asset."""


def field_answer_problems(
    rendered: RenderedFields, accepted: Sequence[Claim], lines_without_concept: Sequence[int]
) -> tuple[str, ...]:
    """
    Each field line of a rendering needs an answer: an accepted meaning of this submission or a meaning claim in
    force with the field as its asset, or its line number in `lines_without_concept`. A listed line number must be
    a field line whose field has no meaning in this submission.
    """
    meant_here: set[str] = set()
    for claim in accepted:
        match claim.statement:
            case Meaning(asset=asset):
                meant_here.add(key_of(asset))
            case _:
                continue
    problems: list[str] = []
    for number in sorted(set(lines_without_concept)):
        key = rendered.lines.get(number)
        if key is None:
            problems.append(
                f"lines_without_concept: line {number} is not a field line of the unit: list only the line numbers "
                "of field lines"
            )
        elif key in meant_here:
            problems.append(
                f"lines_without_concept: line {number} renders {key}, which has a meaning in this submission: the "
                "two answers contradict each other, so keep one"
            )
    unanswered = [
        f"line {number} {key}"
        for number, key in sorted(rendered.lines.items())
        if key not in meant_here and key not in rendered.meant and number not in lines_without_concept
    ]
    if unanswered:
        problems.append(
            f"each field line needs an answer, and these have none: {', '.join(unanswered)}. State a meaning of each "
            "such field, or put its line number into lines_without_concept"
        )
    return tuple(problems)


def codebase_problems(findings: Mapping[int, Finding], codebases_of_others: AbstractSet[str]) -> list[Problem]:
    """A codebase belongs to the project that declared it."""
    problems: list[Problem] = []
    for position, finding in findings.items():
        match finding.statement:
            case CodebaseDeclaration(ref=ref) if key_of(ref) in codebases_of_others:
                problems.append(Problem((position,), f"{key_of(ref)} belongs to another project"))
            case _:
                continue
    return problems


def citation_problem(finding: Finding, unit: SourceUnit) -> str | None:
    if finding.first_line < unit.first_line or finding.last_line > unit.last_line:
        return (
            f"lines {finding.first_line}-{finding.last_line} are outside the unit, "
            f"which holds lines {unit.first_line}-{unit.last_line}"
        )
    cited = unit.lines[finding.first_line - unit.first_line : finding.last_line - unit.first_line + 1]
    if not quote_occurs(finding.quote, "\n".join(cited)):
        return f"the quote is not in lines {finding.first_line}-{finding.last_line}: {finding.quote!r}"
    return None


def speaker_problem(finding: Finding, transcript: Transcript | None) -> str | None:
    """
    A speaker label occurs in a line of the stored text of the transcript at or before the last cited line, with
    each run of whitespace as one space and without letter case. Only a passage of a transcript has a speaker.
    """
    match finding.speaker, transcript:
        case None, _:
            return None
        case str() as label, None:
            return (
                f"the speaker {label!r} says a passage of a transcript, and this document is not a transcript: "
                "leave speaker out"
            )
        case str() as label, Transcript(lines=lines):
            spoken = " ".join(label.split()).casefold()
            if any(spoken in " ".join(line.split()).casefold() for line in lines[: finding.last_line]):
                return None
            return (
                f"the speaker {label!r} is not in the text at or before line {finding.last_line}: give the label "
                "as the transcript writes it, or leave speaker out when the text does not show who speaks"
            )
        case _ as unreachable:
            assert_never(unreachable)


def undeclared_problems(
    findings: Mapping[int, Finding], declared: AbstractSet[str], lapsed: Mapping[int, str]
) -> list[Problem]:
    """
    Suggest same-name things. A thing that a finding declares is known, and so is each container on its key path:
    the server states a container that no claim declares. A finding in `lapsed` stays out of force, so it declares
    nothing to the other findings; a mention of what only it declares names its cause.
    """
    known = declared | {
        key_of(ref)
        for position, finding in findings.items()
        if position not in lapsed
        for ref in declared_on_path(finding.statement)
    }
    lapsed_declarers: defaultdict[str, list[int]] = defaultdict(list)
    for position in lapsed:
        for ref in declared_on_path(findings[position].statement):
            lapsed_declarers[key_of(ref)].append(position)
    mentioned_in: defaultdict[tuple[str, str | None], list[int]] = defaultdict(list)
    for position, finding in findings.items():
        own = {key_of(ref) for ref in declared_on_path(finding.statement)}
        for key in undeclared([finding.statement], known | own):
            mentioned_in[key, undeclared_home_words(finding.statement, key)].append(position)

    def suggestion(key: str) -> str:
        kind = key.split(":", 1)[0]
        last_name = key.rsplit("/", 1)[-1]
        similar = sorted(
            other for other in declared if other.split(":", 1)[0] == kind and other.rsplit("/", 1)[-1] == last_name
        )
        return f"; declared with that name: {', '.join(similar[:3])}" if similar else ""

    def hint(key: str) -> str:
        known_kind = known_kind_hint(stored_ref(key))
        return "" if known_kind is None else f"; {known_kind}"

    def cause(key: str) -> str:
        declarers = lapsed_declarers[key]
        return (
            f"{key} is declared only by {', '.join(f'findings.{position}' for position in declarers)}, whose "
            f"statement stays out of force: {lapsed[declarers[0]]}"
        )

    return [
        Problem(
            tuple(found),
            cause(key)
            if key in lapsed_declarers
            else f"{f'{key} is not declared' if home is None else home}{suggestion(key)}{hint(key)}",
        )
        for (key, home), found in mentioned_in.items()
    ]


def dependency_problems(
    findings: Mapping[int, Finding], refused: Mapping[int, Finding], declared: AbstractSet[str]
) -> list[Problem]:
    """Mentions of things that only refused findings declare, or that only their key paths hold."""
    known = declared | {key_of(ref) for finding in findings.values() for ref in declared_on_path(finding.statement)}
    declarers: defaultdict[str, list[int]] = defaultdict(list)
    for position, finding in refused.items():
        for ref in declared_on_path(finding.statement):
            declarers[key_of(ref)].append(position)
    return [
        Problem(
            (position,),
            f"{key} is declared only by the refused {', '.join(f'findings.{other}' for other in declarers[key])}",
        )
        for position, finding in findings.items()
        for key in undeclared([finding.statement], known)
        if key in declarers
    ]


def dataset_of(ref: DatasetRef | FieldRef) -> DatasetRef:
    match ref:
        case DatasetRef():
            return ref
        case FieldRef():
            return ref.container
        case _:
            assert_never(ref)


def dataset_flows(statements: Iterable[AnyStatement]) -> tuple[DatasetFlow, ...]:
    """Dataset pairs the derivations connect, in order."""
    flows = (
        DatasetFlow(source=dataset_of(statement.source), target=dataset_of(statement.target))
        for statement in statements
        if isinstance(statement, Derivation)
    )
    return tuple(dict.fromkeys(flow for flow in flows if flow.source != flow.target))


def rule_scopes(findings: Mapping[int, Finding]) -> list[tuple[int, RuleScope]]:
    return [
        (position, finding.statement)
        for position, finding in findings.items()
        if isinstance(finding.statement, RuleScope)
    ]


def rule_problems(findings: Mapping[int, Finding], grounding: Grounding) -> list[Problem]:
    """Required rule needs downstream scope. Names each derivation of the flow."""
    scoped = {
        (key_of(scope.rule), key_of(scope.scope))
        for scope in (*grounding.held_scopes, *(scope for _, scope in rule_scopes(findings)))
    }
    positions: defaultdict[DatasetFlow, list[int]] = defaultdict(list)
    for position, finding in findings.items():
        for flow in dataset_flows([finding.statement]):
            positions[flow].append(position)
    problems: list[Problem] = []
    for flow, found in positions.items():
        source, target = key_of(flow.source), key_of(flow.target)
        for required in grounding.required_rules.get(source, ()):
            if (required.rule, target) in scoped:
                continue
            expression = "" if required.expression is None else f" [{required.expression}]"
            problems.append(
                Problem(
                    tuple(found),
                    f"{required.rule}{expression} is required on {source}, and {target} derives from it: add a "
                    f"rule_scope of this rule on {target}, with status holds if the process applies the rule and "
                    "required if it does not",
                )
            )
    return problems


def dataset_named_by(ref: Ref) -> DatasetRef | None:
    """The dataset, or a field's dataset."""
    match ref:
        case DatasetRef() | FieldRef():
            return dataset_of(ref)
        case (
            SystemRef()
            | CodebaseRef()
            | PartRef()
            | NamespaceRef()
            | ProcessRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | OpenRef()
        ):
            return None
        case _:
            assert_never(ref)


def rule_comparison_datasets(findings: Sequence[Finding], declared: AbstractSet[str]) -> list[str]:
    """Datasets for new rule checks."""
    declares_new_rule = any(
        isinstance(statement := finding.statement, RuleDeclaration) and key_of(statement.ref) not in declared
        for finding in findings
    )
    if not declares_new_rule:
        return []
    refs: list[Ref] = []
    for finding in findings:
        refs.extend(mentioned_by(finding.statement))
        declared_ref = declared_by(finding.statement)
        if declared_ref is not None:
            refs.append(declared_ref)
    return sorted({key_of(dataset) for ref in refs if (dataset := dataset_named_by(ref)) is not None})


def comparable_expression(expression: str) -> str:
    return " ".join(expression.casefold().split())


def repeated_rule_problems(findings: Mapping[int, Finding], grounding: Grounding) -> list[Problem]:
    """Same expression, same rule."""
    in_scope: dict[str, tuple[str, str]] = {}
    for dataset, rules in grounding.rules_in_scope.items():
        for existing in rules:
            if existing.expression is not None:
                in_scope.setdefault(existing.rule, (comparable_expression(existing.expression), dataset))
    problems: list[Problem] = []
    for position, finding in findings.items():
        statement = finding.statement
        if not isinstance(statement, RuleDeclaration) or statement.expression is None:
            continue
        rule = key_of(statement.ref)
        if rule in grounding.declared:
            continue
        expression = comparable_expression(statement.expression)
        problems.extend(
            Problem(
                (position,),
                f"{rule} has the expression of {existing}, which is in scope on {dataset}: "
                f"use {existing} instead of declaring a new rule",
            )
            for existing, (other, dataset) in in_scope.items()
            if existing != rule and other == expression
        )
    return problems


def routine_homes(
    findings: Mapping[int, Finding], document: str, repo_system: SystemRef | None
) -> tuple[Mapping[int, Finding], tuple[str, ...]]:
    """
    A SQL file defines no function or class in code: a process below its path, with the codebase as home, is a
    routine that the file creates in a database. When the repo has a system, each such process and each mention of
    it gets the system as home and its qualified name, split at the dots, as path, with a note that gives the key
    that was stored. Without a system, the findings stay as written.
    """
    if repo_system is None or PurePosixPath(document).suffix.casefold() != ".sql":
        return findings, ()
    moved: dict[str, tuple[ProcessRef, ProcessRef]] = {}
    for finding in findings.values():
        match finding.statement:
            case ProcessDeclaration(ref=ProcessRef(home=CodebaseRef() as home) as ref) if document.startswith(
                f"{key_of(home)}/"
            ):
                expected = tuple(document.removeprefix(f"{key_of(home)}/").split("/"))
                routine = ref.path[len(expected) :]
                if ref.path[: len(expected)] == expected and routine:
                    path = tuple(part for name in routine for part in name.split(".") if part.strip())
                    moved[key_of(ref)] = (ref, ProcessRef(kind="process", home=repo_system, path=path))
            case _:
                pass
    if not moved:
        return findings, ()
    stored = {
        json.dumps(old.model_dump(mode="json"), sort_keys=True): new.model_dump(mode="json")
        for old, new in moved.values()
    }

    def renamed(fields: dict[str, JsonValue]) -> dict[str, JsonValue]:
        new = stored.get(json.dumps(fields, sort_keys=True))
        return fields if new is None else TypeAdapter(dict[str, JsonValue]).validate_python(new)

    return (
        {
            position: finding.model_copy(update={"statement": with_refs_renamed(finding.statement, renamed)})
            for position, finding in findings.items()
        },
        tuple(
            f"note: {key} is a routine that the SQL file creates in a database, so it was stored as {key_of(new)}."
            for key, (_, new) in moved.items()
        ),
    )


def process_path_problems(findings: Mapping[int, Finding], document: str) -> list[Problem]:
    """Process names start with file path."""
    problems: list[Problem] = []
    for position, finding in findings.items():
        if not isinstance(finding.statement, ProcessDeclaration):
            continue
        ref = finding.statement.ref
        match ref.home:
            case SystemRef():
                continue
            case CodebaseRef() as home:
                prefix = f"{key_of(home)}/"
            case _:
                assert_never(ref.home)
        if not document.startswith(prefix):
            continue
        expected = tuple(document.removeprefix(prefix).split("/"))
        if ref.path[: len(expected)] != expected:
            problems.append(
                Problem(
                    (position,),
                    f"{key_of(ref)} must start with the parts of its file's path: "
                    f"{key_of(ProcessRef(kind='process', home=home, path=expected))}, then the qualified name of the "
                    "function or class; a routine that the file creates in a database has the system as home",
                )
            )
    return problems


def boundary_problems(
    findings: Mapping[int, Finding], unit: SourceUnit, grounding: Grounding, lapsed: Mapping[int, str]
) -> list[Problem]:
    """Each finding's own problems. `lapsed`: the cause of each finding that stays out of force."""
    return [
        *(
            Problem((position,), problem)
            for position, finding in findings.items()
            if (problem := citation_problem(finding, unit)) is not None
        ),
        *(
            Problem((position,), problem)
            for position, finding in findings.items()
            if (problem := speaker_problem(finding, grounding.transcript)) is not None
        ),
        *process_path_problems(findings, unit.document),
        *codebase_problems(findings, grounding.codebases_of_others),
        *undeclared_problems(findings, grounding.declared, lapsed),
        *rule_problems(findings, grounding),
        *repeated_rule_problems(findings, grounding),
        *(
            Problem((problem.position,), problem.text)
            for problem in glossary_problems(
                {position: finding.statement for position, finding in findings.items()}, grounding.glossaries
            )
        ),
    ]


def finding_claim(finding: Finding, unit: SourceUnit, producer: Agent, recorded: AwareDatetime) -> Claim:
    """The claim of a finding: its statement with the passage that it quotes from the unit."""
    return Claim.record(
        finding.statement,
        Passage(
            kind="passage",
            document=unit.document,
            revision=unit.revision,
            first_line=finding.first_line,
            last_line=finding.last_line,
            quote=finding.quote,
        ),
        producer,
        recorded,
    )


def accept_extraction(
    findings: Mapping[int, Finding], unit: SourceUnit, grounding: Grounding, producer: Agent, recorded: AwareDatetime
) -> Checked:
    """
    Leave out each finding of a rendering that is not a meaning. Refuse findings with problems and those that need
    them. Accept the rest.
    """
    findings, left_out = rendering_meanings(findings) if grounding.rendering else (findings, ())
    findings, moved = routine_homes(findings, unit.document, grounding.repo_system)
    notes = (*left_out, *moved)
    claims = {position: finding_claim(finding, unit, producer, recorded) for position, finding in findings.items()}
    lapsed = {
        position: cause for position, claim in claims.items() if (cause := grounding.standing.lapse(claim)) is not None
    }
    problems = boundary_problems(findings, unit, grounding, lapsed)
    refused = {position for problem in problems for position in problem.positions}
    while True:
        kept = {position: finding for position, finding in findings.items() if position not in refused}
        in_force = {position: finding for position, finding in kept.items() if position not in lapsed}
        more = [
            *dependency_problems(in_force, {position: findings[position] for position in refused}, grounding.declared),
            *rule_problems(kept, grounding),
        ]
        if not more:
            break
        problems.extend(more)
        refused |= {position for problem in more for position in problem.positions}
    return Checked(
        claims=tuple(claims[position] for position in kept),
        refused=tuple(sorted(refused)),
        problems=tuple(problem.line for problem in problems),
        connections=tuple(finding.connections for finding in kept.values()),
        speakers=tuple(finding.speaker for finding in kept.values()),
        notes=notes,
    )
