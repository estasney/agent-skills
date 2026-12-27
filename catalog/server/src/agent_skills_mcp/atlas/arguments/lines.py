import json
from collections.abc import Mapping
from typing import assert_never

from pydantic import ValidationError

from agent_skills_mcp.atlas.arguments.problems import ArgumentProblem, ArgumentProblems
from agent_skills_mcp.atlas.arguments.schema import ArgumentSchema


def write_problem_line(where: str, problem: ArgumentProblem, accepted: list[str]) -> str:
    """
    The line for one problem. `where` names the argument and the part of it, such as `decisions[1].entity`.
    `accepted` is the sentence that says what the schema accepts there, when the schema has a description.
    The line shows a sent text, number or null, and cuts a long text. It does not show a sent list or object.
    The sentence that a validator raised is the whole explanation.
    For a text that does not match a pattern, the line gives the accepted sentence and not the regular expression.
    """
    match problem.input:
        case list() | dict():
            start = f"{where}:"
        case str() as text if len(text) > 80:
            start = f"{where} is {json.dumps(text[:80] + '…', ensure_ascii=False)}."
        case str() | int() | float() | None:
            start = f"{where} is {json.dumps(problem.input, ensure_ascii=False)}."
        case _ as never:
            assert_never(never)
    if problem.type == "value_error":
        return f"{start} {problem.msg.removeprefix('Value error, ')}"
    described_pattern = problem.type == "string_pattern_mismatch" and bool(accepted)
    wrong = "It does not have the accepted form" if described_pattern else problem.msg
    return ". ".join([f"{start} {wrong}", *accepted])


def describe_problems_at(
    schema: ArgumentSchema, definitions: Mapping[str, ArgumentSchema], where: str, problems: list[ArgumentProblem]
) -> list[str]:
    """
    The lines for the problems at one node of the schema and below it. A part outside the schema has no description.
    At a union, Pydantic reports the problems of every form, and the part of `loc` after the union names the form.
    The lines are those of the one form with the fewest lines.
    When more than one form has the fewest, one line names the keys of each form.
    """
    node = schema.follow(definitions)
    accepted = [f"Accepted: {node.description.partition('\n')[0].rstrip('.')}"] if node.description else []
    lines = [write_problem_line(where, problem, accepted) for problem in problems if not problem.loc]
    below: dict[str | int, list[ArgumentProblem]] = {}
    for problem in problems:
        if problem.loc:
            below.setdefault(problem.loc[0], []).append(problem.model_copy(update={"loc": problem.loc[1:]}))
    forms: dict[str | int, ArgumentSchema] = {
        form.ref.removeprefix("#/$defs/"): form for form in node.any_of if form.ref is not None
    }
    if below and below.keys() <= forms.keys():
        by_form = [describe_problems_at(forms[name], definitions, where, found) for name, found in below.items()]
        fewest = min(len(found) for found in by_form)
        closest = [found for found in by_form if len(found) == fewest]
        if len(closest) == 1:
            return [*lines, *closest[0]]
        keys = [", ".join(form.follow(definitions).properties) for form in forms.values()]
        named = [f"A form has the keys {' or '.join(f'{{{each}}}' for each in keys)}"] if all(keys) else []
        return [*lines, ". ".join([f"{where}: It matches none of the accepted forms", *accepted, *named])]
    for part, found in below.items():
        match part:
            case int():
                lines += describe_problems_at(node.items or ArgumentSchema(), definitions, f"{where}[{part}]", found)
            case str():
                child = node.properties.get(part, ArgumentSchema())
                lines += describe_problems_at(child, definitions, f"{where}.{part}" if where else part, found)
            case _ as never:
                assert_never(never)
    return lines


def describe_argument_problems(error: ValidationError, parameters: Mapping[str, object]) -> list[str]:
    """
    One plain line for each problem that Pydantic found in the arguments of a tool call, in the order of Pydantic.
    `parameters` is the JSON schema of the arguments of the tool.
    A line says where the problem is, what was sent, what is wrong, and the first line of the description there.
    """
    schema = ArgumentSchema.model_validate(parameters)
    problems = ArgumentProblems.model_validate_json(error.json(include_url=False)).root
    return describe_problems_at(schema, schema.definitions, "", problems)
