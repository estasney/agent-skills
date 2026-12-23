from pydantic import JsonValue

from .problems import format_value
from .schema import resolve_reference


def describe_bounds(schema: dict[str, JsonValue], unit: str) -> list[str]:
    return [
        f"{word} {schema[key]}{unit}"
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


def describe_accepted(schema: JsonValue, root: JsonValue) -> str:
    match resolve_reference(schema, root):
        case {"anyOf": list(options)} | {"oneOf": list(options)}:
            return " or ".join(describe_accepted(option, root) for option in options)
        case {"enum": list(values)}:
            return "one of " + ", ".join(format_value(value) for value in values)
        case {"const": value}:
            return f"exactly {format_value(value)}"
        case {"type": "string", **rest}:
            return ", ".join(
                [
                    "a string",
                    *([f"matching {rest['pattern']}"] if "pattern" in rest else []),
                    *describe_bounds(rest, " characters"),
                ]
            )
        case {"type": "integer" | "number" as kind, **rest}:
            return ", ".join(["an integer" if kind == "integer" else "a number", *describe_bounds(rest, "")])
        case {"type": "boolean"}:
            return "true or false"
        case {"type": "null"}:
            return "null"
        case {"type": "array", **rest}:
            return ", ".join(
                [f"a list of {describe_accepted(rest.get('items', {}), root)}", *describe_bounds(rest, " items")]
            )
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
