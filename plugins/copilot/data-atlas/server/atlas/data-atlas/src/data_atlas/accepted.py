from pydantic import JsonValue

from .problems import shown
from .schema import resolve


def bounds(schema: dict[str, JsonValue], unit: str) -> list[str]:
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


def described(schema: JsonValue, root: JsonValue) -> str:
    match resolve(schema, root):
        case {"anyOf": list(options)} | {"oneOf": list(options)}:
            return " or ".join(described(option, root) for option in options)
        case {"enum": list(values)}:
            return "one of " + ", ".join(shown(value) for value in values)
        case {"const": value}:
            return f"exactly {shown(value)}"
        case {"type": "string", **rest}:
            return ", ".join(
                [
                    "a string",
                    *([f"matching {rest['pattern']}"] if "pattern" in rest else []),
                    *bounds(rest, " characters"),
                ]
            )
        case {"type": "integer" | "number" as kind, **rest}:
            return ", ".join(["an integer" if kind == "integer" else "a number", *bounds(rest, "")])
        case {"type": "boolean"}:
            return "true or false"
        case {"type": "null"}:
            return "null"
        case {"type": "array", **rest}:
            return ", ".join([f"a list of {described(rest.get('items', {}), root)}", *bounds(rest, " items")])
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


def field_names(schema: JsonValue) -> str:
    match schema:
        case {"properties": dict(properties)} if properties:
            return "only " + ", ".join(properties)
        case _:
            return "no fields"
