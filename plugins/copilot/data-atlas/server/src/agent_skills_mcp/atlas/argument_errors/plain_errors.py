import json
from collections.abc import Mapping
from itertools import groupby
from typing import assert_never

from pydantic import ValidationError
from pydantic_core import ErrorDetails

from agent_skills_mcp.atlas.argument_errors.schema import ArgumentSchema, Discriminator


def start_line(where: str, sent: object) -> str:
    """The start of a line: where the error is and what was sent there."""
    match sent:
        case str() as text if len(text) > 80:
            return f"{where} is {json.dumps(text[:80] + '…', ensure_ascii=False)}."
        case str() | int() | float() | None:
            return f"{where} is {json.dumps(sent, ensure_ascii=False)}."
        case _:
            return f"{where}:"


def write_error_line(where: str, error: ErrorDetails, accepted: list[str]) -> str:
    """The line for one error. `where` names the argument and the part of it, such as `resolutions[1].entity`."""
    start = start_line(where, error["input"])
    if error["type"] == "value_error":
        return f"{start} {error['msg'].removeprefix('Value error, ')}"
    described_pattern = error["type"] == "string_pattern_mismatch" and bool(accepted)
    wrong = "It does not have the accepted form" if described_pattern else error["msg"]
    return ". ".join([f"{start} {wrong}", *accepted])


def write_tag_line(
    where: str, error: ErrorDetails, discriminator: Discriminator, by_ref: Mapping[str, ArgumentSchema]
) -> str:
    """
    The line for a tagged union whose tag is missing or is not an accepted tag.
    Each accepted tag is shown as the schema has it, so a text has quotes and `true` has none.
    """
    key = f"{where}.{discriminator.property_name}"
    accepted = " or ".join(
        json.dumps(by_ref[ref].properties[discriminator.property_name].const, ensure_ascii=False)
        for ref in discriminator.mapping.values()
    )
    match error["input"]:
        case {discriminator.property_name: tag}:
            return f"{start_line(key, tag)} It must be {accepted}"
        case _:
            return f"{key} is missing. It must be {accepted}"


def describe_errors_at(
    schema: ArgumentSchema, by_ref: Mapping[str, ArgumentSchema], where: str, errors: list[ErrorDetails], depth: int
) -> list[str]:
    """The lines for the errors at one node of the schema and below it. `depth` is the part of `loc` that the node is at."""
    node = schema.follow(by_ref)
    accepted = [f"Accepted: {node.description.partition('\n')[0].rstrip('.')}"] if node.description else []
    lines = [
        write_tag_line(where, error, node.discriminator, by_ref)
        if node.discriminator is not None and error["type"] in {"union_tag_not_found", "union_tag_invalid"}
        else write_error_line(where, error, accepted)
        for error in errors
        if len(error["loc"]) == depth
    ]
    # Pydantic reports the errors below one place one after the other, so each place is one run.
    below = (error for error in errors if len(error["loc"]) > depth)
    for part, run in groupby(below, key=lambda error: error["loc"][depth]):
        found = list(run)
        match part, node.discriminator:
            case int(), Discriminator(mapping=mapping):
                # Pydantic writes the tag `false` as 0 and the tag `true` as 1. The schema has the words.
                tagged = by_ref[mapping[json.dumps(bool(part))]]
                lines += describe_errors_at(tagged, by_ref, where, found, depth + 1)
            case int(), None:
                lines += describe_errors_at(
                    node.items or ArgumentSchema(), by_ref, f"{where}[{part}]", found, depth + 1
                )
            case str(), Discriminator(mapping=mapping) if part in mapping:
                lines += describe_errors_at(by_ref[mapping[part]], by_ref, where, found, depth + 1)
            case str(), _:
                child = node.properties.get(part, ArgumentSchema())
                lines += describe_errors_at(child, by_ref, f"{where}.{part}" if where else part, found, depth + 1)
            case _ as never:
                assert_never(never)
    return lines


def describe_argument_errors(error: ValidationError, parameters: Mapping[str, object]) -> list[str]:
    """One plain line for each error that Pydantic found in the arguments of a tool call."""
    schema = ArgumentSchema.model_validate(parameters)
    by_ref = {f"#/$defs/{name}": node for name, node in schema.definitions.items()}
    return describe_errors_at(schema, by_ref, "", error.errors(include_url=False), 0)
