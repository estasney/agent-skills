from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import assert_never

from fastmcp.tools import Tool, ToolResult
from sqlalchemy import Engine

from agent_skills_mcp.atlas.apache.mapping import (
    Chosen,
    ConflictCause,
    InConflict,
    MergeWithoutEffect,
    NotExported,
    NotRecognized,
    OtherGlossary,
    ParentCycle,
    Superseded,
    build_export,
)
from agent_skills_mcp.atlas.apache.store import read_snapshot
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.claims import Found, State
from agent_skills_mcp.atlas.index import read_merges, read_supports
from agent_skills_mcp.atlas.precedence import FieldChoice, FieldContent, Precedence, SingleValuedField
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.render import counted, describe
from agent_skills_mcp.atlas.statements import mentioned_by
from agent_skills_mcp.atlas.support import Support
from agent_skills_mcp.deps import GetReaderDep, GetServerSettingsDep
from agent_skills_mcp.models.atlas import AnyProjectId
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.text_tools import plain_tool
from agent_skills_mcp.tools.atlas_build import unknown_project
from agent_skills_mcp.tools.atlas_lookup import (
    Line,
    Stated,
    as_kept,
    by_precedence,
    empty_atlas_refusal,
    facts,
    rendered,
)
from agent_skills_mcp.tools.atlas_track import Page, paged


@dataclass(frozen=True)
class FieldValues:
    """The values that the claims not rejected give one single-valued field: one line for each text."""

    field: SingleValuedField
    values: tuple[Line, ...]


@dataclass(frozen=True)
class NotSelected:
    """A value that the order of its field does not select, with the step that decided against it."""

    line: Line
    decided_at: str


@dataclass(frozen=True)
class Conflict:
    """
    A single-valued field with two or more values. `by_person` is true when a person stated or upheld the claim of
    the selected value. `mentions` counts the claims that mention `element`. The content of the field tells a fact
    conflict from a wording conflict.
    """

    field: SingleValuedField
    selected: Line
    others: tuple[NotSelected, ...]
    by_person: bool
    element: str
    mentions: int


@dataclass(frozen=True)
class OtherEntry:
    """A statement that the export leaves out because of a conflict that no conflict of the report holds."""

    found: Found
    cause: ConflictCause


def conflicts_among(lines: Iterable[Line]) -> list[FieldValues]:
    """
    Each single-valued field that the lines give two or more texts, with one line for each text that holds only the
    claims of that field. One line can hold the claims of two fields, so the claims are collected by field.
    """
    by_field: defaultdict[SingleValuedField, dict[str, list[Stated]]] = defaultdict(dict)
    for line in lines:
        for stated in line.stated:
            if stated.field is not None:
                by_field[stated.field].setdefault(line.text, []).append(stated)
    return [
        FieldValues(field, tuple(Line(text, tuple(stated)) for text, stated in texts.items()))
        for field, texts in by_field.items()
        if len(texts) > 1
    ]


def mention_counts(kept: Iterable[Found]) -> Counter[str]:
    """By key, the count of claims whose statement mentions the element. A claim counts once for each element."""
    return Counter(key for item in kept for key in {key_of(ref) for ref in mentioned_by(item.claim.statement)})


def decided_at(field: SingleValuedField, selected: Support, other: Support) -> str:
    """The step of the order of the field at which the selected claim comes before the other."""
    match field.choice:
        case FieldChoice.precedence:
            return Precedence.of(selected, field.order).deciding_step(Precedence.of(other, field.order)).value
        case FieldChoice.latest:
            return FieldChoice.latest.value
        case _:
            assert_never(field.choice)


def build_conflicts(
    fields: Iterable[FieldValues], supports: Mapping[ClaimId, Support], mentions: Counter[str]
) -> list[Conflict]:
    """
    One conflict for each field, its values in the order of the field, the selected value first. The conflicts that
    no person decided come first, then those that a person decided; in each part the element that more claims
    mention first, then by the field.
    """
    conflicts: list[Conflict] = []
    for item in fields:
        selected, *others = by_precedence(item.values, supports)
        chosen = supports[selected.stated[0].found.claim.id]
        element = item.field.identity[1]
        conflicts.append(
            Conflict(
                field=item.field,
                selected=selected,
                others=tuple(
                    NotSelected(line, decided_at(item.field, chosen, supports[line.stated[0].found.claim.id]))
                    for line in others
                ),
                by_person=Precedence.of(chosen, item.field.order).by_person,
                element=element,
                mentions=mentions[element],
            )
        )
    return sorted(conflicts, key=lambda conflict: (conflict.by_person, -conflict.mentions, conflict.field.identity))


def other_entries(
    not_exported: Iterable[NotExported | InConflict | NotRecognized],
    found: Mapping[ClaimId, Found],
    fields: Iterable[FieldValues],
) -> list[OtherEntry]:
    """Each conflict entry of the export whose claim no value of the fields holds, in the order of the export."""
    held = {stated.found.claim.id for item in fields for line in item.values for stated in line.stated}
    entries: list[OtherEntry] = []
    for entry in not_exported:
        match entry:
            case InConflict(claim=claim, cause=cause) if claim not in held:
                entries.append(OtherEntry(found[claim], cause))
            case InConflict() | NotExported() | NotRecognized():
                continue
            case _:
                assert_never(entry)
    return entries


def cause_words(cause: ConflictCause) -> str:
    match cause:
        case Chosen(selected=selected, step=step):
            return f"the export selected {selected} at the step {step.value}"
        case Superseded(selected=selected):
            return f"the later statement {selected} stands"
        case ParentCycle():
            return "its category closes a parent cycle"
        case OtherGlossary(glossary=glossary):
            return f"its category is in another glossary than {glossary}"
        case MergeWithoutEffect(why=why):
            return f"the merge joins nothing: {why.value}"
        case _:
            assert_never(cause)


def conflict_lines(conflict: Conflict, supports: Mapping[ClaimId, Support]) -> list[str]:
    """The field and its count of mentions, then each value with its support, the selected value first."""
    lines = [
        Line(
            f"{' '.join(conflict.field.identity)} "
            f"({counted(conflict.mentions, 'statement')} mention {conflict.element})",
            (),
        ),
        replace(conflict.selected, text=f"  selected: {conflict.selected.text}"),
        *(
            replace(other.line, text=f"  not selected ({other.decided_at}): {other.line.text}")
            for other in conflict.others
        ),
    ]
    return rendered(lines, supports).splitlines()


def report_lines(
    conflicts: Sequence[Conflict], others: Sequence[OtherEntry], supports: Mapping[ClaimId, Support]
) -> list[str]:
    """
    The counts, then the parts: the questions, the conflicts that a person decided, the descriptions with more than
    one wording that no person decided, the other entries. A question is a fact conflict that no person decided.
    """
    questions: list[Conflict] = []
    wordings: list[Conflict] = []
    decided: list[Conflict] = []
    for conflict in conflicts:
        if conflict.by_person:
            decided.append(conflict)
            continue
        match conflict.field.content:
            case FieldContent.fact:
                questions.append(conflict)
            case FieldContent.wording:
                wordings.append(conflict)
            case _:
                assert_never(conflict.field.content)
    if not conflicts and not others:
        return [
            "no conflict: no single-valued field has two values, and the export leaves no statement out because of "
            "a conflict"
        ]
    parts = [
        (
            "without a decision of a person, the most mentioned element first. To decide one, uphold the claim of a "
            "value with atlas_record_verdicts, or state the value with atlas_declare:",
            [line for conflict in questions for line in conflict_lines(conflict, supports)],
        ),
        (
            "decided by a person, with the values that sources state against the decision:",
            [line for conflict in decided for line in conflict_lines(conflict, supports)],
        ),
        (
            "descriptions with more than one wording, without a decision of a person, the most mentioned element "
            "first. The atlas shows and exports the selected wording, so no decision is necessary. To choose another "
            "wording, uphold its claim with atlas_record_verdicts:",
            [line for conflict in wordings for line in conflict_lines(conflict, supports)],
        ),
        (
            "other statements not exported because of a conflict:",
            [
                line
                for entry in others
                for line in rendered(
                    [
                        Line(
                            f"  {describe(entry.found.claim.statement)}: {cause_words(entry.cause)}",
                            (Stated(entry.found, "", None),),
                        )
                    ],
                    supports,
                ).splitlines()
            ],
        ),
    ]
    return [
        f"conflicts: {len(questions)} without a decision of a person, {len(wordings)} descriptions with more than "
        f"one wording, {len(decided)} decided by a person, {len(others)} other statements not exported because of "
        "a conflict",
        *(line for header, shown in parts if shown for line in (header, *shown)),
    ]


def read_report(reader: Engine) -> list[str]:
    """
    One reader transaction. The claims not rejected, as they read for the kept elements, give the conflicts, as the
    export and the lookups read them. The export gives the other conflict entries.
    """
    with reader.begin() as connection:
        snapshot = read_snapshot(connection)
        found = {
            stored.claim.id: Found(stored.claim, stored.state)
            for stored in snapshot.claims
            if stored.state is not State.rejected
        }
        kept = as_kept(found.values(), read_merges(connection))
        fields = conflicts_among(facts(("", item) for item in kept))
        others = other_entries(build_export(snapshot, AtlasRelease()).not_exported, found, fields)
        supports = read_supports(
            connection,
            [
                *(stated.found for item in fields for line in item.values for stated in line.stated),
                *(entry.found for entry in others),
            ],
        )
    return report_lines(build_conflicts(fields, supports, mention_counts(kept)), others, supports)


@plain_tool
def atlas_report(
    page: Page = 1,
    project: AnyProjectId = None,
    settings: ServerSettings = GetServerSettingsDep,
    reader: Engine = GetReaderDep,
) -> ToolResult:
    """
    List each conflict of the atlas. A conflict is a single-valued field, such as the description of a dataset, to
    which the claims that are not rejected give two or more different values. A conflict of a field that holds the
    words of a source, such as a description, is a wording conflict; each other conflict is a fact conflict. The
    first line counts the conflicts of each part. Then the parts, in this order: the fact conflicts that no person
    decided, the questions, the element that more statements mention first; the conflicts that a person decided,
    with the values that sources state against the decision; the wording conflicts that no person decided, which
    need no decision, in the order of the questions; the other statements that the export leaves out because of a
    conflict, each with its cause. Each conflict shows its selected value first, the value that the export writes
    and that lookups show first, then each other value with the step of the order that decided against it. Each
    value shows its support. To decide a conflict, uphold the claim of a value with atlas_record_verdicts, or state
    the value with atlas_declare. A run does not wait for an answer. Gaps are in atlas_export_gaps and coverage in
    atlas_coverage. One page fits one tool result: read every page. Writes nothing.
    """
    if (refusal := unknown_project(project, reader)) is not None:
        return refusal
    if refusal := empty_atlas_refusal(reader):
        return refusal
    return paged(read_report(reader), page, settings)


ATLAS_REPORT_TOOLS: list[Tool] = [atlas_report]
