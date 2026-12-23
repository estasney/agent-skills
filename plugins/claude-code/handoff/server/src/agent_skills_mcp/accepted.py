from pydantic import JsonValue

from agent_skills_mcp.problems import format_value
from agent_skills_mcp.schema import resolve_reference


def describe_bounds(schema: dict[str, JsonValue], unit: str | None) -> list[str]:
    return [
        " ".join([word, str(schema[key]), *([unit] if unit is not None else [])])
        for key, word in (
            ("minimum", "at least"),
            ("exclusiveMinimum", "above"),
            ("maximum", "at most"),
            ("exclusiveMaximum", "below"),
            ("minLength", "at least"),
            ("maxLength", "at most"),
            ("minItems", "at least"),
            ("maxItems", "at most"),
        )
        if key in schema
    ]


def describe_limits(bounds: list[str], word: str) -> str:
    return f"{word}{' and '.join(bounds)}" if bounds else ""


def describe_accepted(schema: JsonValue, root: JsonValue) -> str:
    match resolve_reference(schema, root):
        case {"anyOf": list(options)} | {"oneOf": list(options)}:
            return " or ".join(describe_accepted(option, root) for option in options)
        case {"enum": list(values)}:
            return "one of " + ", ".join(format_value(value) for value in values)
        case {"const": value}:
            return f"exactly {format_value(value)}"
        case {"type": "string", **rest}:
            pattern = f" matching {rest['pattern']}" if "pattern" in rest else ""
            return f"a string{pattern}{describe_limits(describe_bounds(rest, 'characters'), ' with ')}"
        case {"type": "integer" | "number" as kind, **rest}:
            number = "an integer" if kind == "integer" else "a number"
            return f"{number}{describe_limits(describe_bounds(rest, None), ' ')}"
        case {"type": "boolean"}:
            return "true or false"
        case {"type": "null"}:
            return "null"
        case {"type": "array", **rest}:
            limits = describe_limits(describe_bounds(rest, "items"), " with ")
            return f"a list{limits} where each item is {describe_accepted(rest.get('items', {}), root)}"
        case {"properties": dict(properties), **rest}:
            match rest.get("required"):
                case list(needed):
                    pass
                case _:
                    needed = []
            return "an object with " + ", ".join(
                f"{key} ({'required' if key in needed else 'optional'})" for key in properties
            )
        case _:
            return "any value"


def describe_fields(schema: JsonValue) -> str:
    match schema:
        case {"properties": dict(properties)} if properties:
            return "only " + ", ".join(properties)
        case _:
            return "no fields"
