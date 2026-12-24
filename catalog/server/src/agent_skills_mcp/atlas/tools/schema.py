import json

from pydantic import JsonValue


def resolve_reference(schema: JsonValue, root: JsonValue) -> JsonValue:
    match schema, root:
        case {"$ref": str(ref)}, {"$defs": dict(defs)} if (name := ref.rsplit("/", 1)[-1]) in defs:
            return resolve_reference(defs[name], root)
        case _:
            return schema


def list_branches(schema: JsonValue, root: JsonValue) -> list[JsonValue]:
    match resolve_reference(schema, root):
        case {"anyOf": list(options)} | {"oneOf": list(options)}:
            return [branch for option in options for branch in list_branches(option, root)]
        case other:
            return [other]


def find_tagged_branch(schema: JsonValue, tag: int | str, root: JsonValue) -> JsonValue:
    match resolve_reference(schema, root):
        case {"oneOf": list(options)}:
            return next(
                (each for each in options if each == {"$ref": f"#/$defs/{tag}"}),
                None,
            )
        case _:
            return None


def find_child(branch: JsonValue, part: int | str) -> JsonValue:
    match branch, part:
        case {"items": items}, int():
            return items
        case {"properties": dict(properties)}, str() if part in properties:
            return properties[part]
        case _:
            return None


def step_into(schema: JsonValue, part: int | str, root: JsonValue) -> JsonValue:
    if (branch := find_tagged_branch(schema, part, root)) is not None:
        return branch
    found = [each for branch in list_branches(schema, root) if (each := find_child(branch, part)) is not None]
    return found[0] if found else schema


def find_schema_at(schema: JsonValue, loc: tuple[int | str, ...]) -> JsonValue:
    here = schema
    for part in loc:
        here = step_into(here, part, schema)
    return resolve_reference(here, schema)


def drop_tags(schema: JsonValue, loc: tuple[int | str, ...]) -> tuple[int | str, ...]:
    return tuple(
        part
        for index, part in enumerate(loc)
        if find_tagged_branch(find_schema_at(schema, loc[:index]), part, schema) is None
    )


def compact_schema(schema: JsonValue) -> JsonValue:
    match schema:
        case {"anyOf": [dict() as one, {"type": "null"}]}:
            rest = {key: value for key, value in schema.items() if key not in ("anyOf", "default", "title")}
            return compact_schema({**one, **rest})
        case dict():
            return {
                key: compact_schema(value)
                for key, value in schema.items()
                if key != "title" and not (key == "default" and value in (None, [], False))
            }
        case list():
            return [compact_schema(value) for value in schema]
        case _:
            return schema


def format_value(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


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
