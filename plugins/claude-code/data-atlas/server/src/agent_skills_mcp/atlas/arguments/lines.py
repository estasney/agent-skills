import json
from collections.abc import Mapping
from typing import assert_never

from pydantic import JsonValue, ValidationError

from agent_skills_mcp.atlas.arguments.problems import ArgumentProblem, ArgumentProblems
from agent_skills_mcp.atlas.arguments.schema import ArgumentSchema, Discriminator


def start_line(where: str, sent: JsonValue) -> str:
    """
    The start of a line: where the problem is and what was sent there.
    It shows a sent text, number or null, and cuts a long text. It does not show a sent list or object.
    """
    match sent:
        case list() | dict():
            return f"{where}:"
        case str() as text if len(text) > 80:
            return f"{where} is {json.dumps(text[:80] + '…', ensure_ascii=False)}."
        case str() | int() | float() | None:
            return f"{where} is {json.dumps(sent, ensure_ascii=False)}."
        case _ as never:
            assert_never(never)


def write_problem_line(where: str, problem: ArgumentProblem, accepted: list[str]) -> str:
    """
    The line for one problem. `where` names the argument and the part of it, such as `decisions[1].entity`.
    `accepted` is the sentence that says what the schema accepts there, when the schema has a description.
    The sentence that a validator raised is the whole explanation.
    For a text that does not match a pattern, the line gives the accepted sentence and not the regular expression.
    """
    start = start_line(where, problem.input)
    if problem.type == "value_error":
        return f"{start} {problem.msg.removeprefix('Value error, ')}"
    described_pattern = problem.type == "string_pattern_mismatch" and bool(accepted)
    wrong = "It does not have the accepted form" if described_pattern else problem.msg
    return ". ".join([f"{start} {wrong}", *accepted])


def write_tag_line(where: str, sent: JsonValue, discriminator: Discriminator) -> str:
    """
    The line for a tagged union whose tag is missing or is not an accepted tag.
    `where` names the union, and `sent` is what was sent there.
    The line names the key of the tag and each accepted tag, as the schema has them.
    """
    key = f"{where}.{discriminator.property_name}"
    accepted = " or ".join(json.dumps(tag, ensure_ascii=False) for tag in discriminator.mapping)
    match sent:
        case {discriminator.property_name: tag}:
            return f"{start_line(key, tag)} It must be {accepted}"
        case _:
            return f"{key} is missing. It must be {accepted}"


def describe_problems_at(
    schema: ArgumentSchema, by_ref: Mapping[str, ArgumentSchema], where: str, problems: list[ArgumentProblem]
) -> list[str]:
    """
    The lines for the problems at one node of the schema and below it. A part outside the schema has no description.
    At a tagged union, a tag that is missing or is not an accepted tag gets one line.
    For an accepted tag, Pydantic reports the problems of the node of that tag only.
    The part of `loc` after the union is then the tag. It leads to that node, and it is not a part of `where`.
    """
    node = schema.follow(by_ref)
    accepted = [f"Accepted: {node.description.partition('\n')[0].rstrip('.')}"] if node.description else []
    lines = [
        write_tag_line(where, problem.input, node.discriminator)
        if node.discriminator is not None and problem.type in {"union_tag_not_found", "union_tag_invalid"}
        else write_problem_line(where, problem, accepted)
        for problem in problems
        if not problem.loc
    ]
    below: dict[str | int, list[ArgumentProblem]] = {}
    for problem in problems:
        if problem.loc:
            below.setdefault(problem.loc[0], []).append(problem.model_copy(update={"loc": problem.loc[1:]}))
    for part, found in below.items():
        match part, node.discriminator:
            case int(), _:
                lines += describe_problems_at(node.items or ArgumentSchema(), by_ref, f"{where}[{part}]", found)
            case str(), Discriminator(mapping=mapping) if part in mapping:
                lines += describe_problems_at(by_ref[mapping[part]], by_ref, where, found)
            case str(), _:
                child = node.properties.get(part, ArgumentSchema())
                lines += describe_problems_at(child, by_ref, f"{where}.{part}" if where else part, found)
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
    by_ref = {f"#/$defs/{name}": node for name, node in schema.definitions.items()}
    problems = ArgumentProblems.model_validate_json(error.json(include_url=False)).root
    return describe_problems_at(schema, by_ref, "", problems)
