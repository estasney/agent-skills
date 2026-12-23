from pydantic import JsonValue


def resolve(schema: JsonValue, root: JsonValue) -> JsonValue:
    match schema, root:
        case {"$ref": str(ref)}, {"$defs": dict(defs)}:
            return resolve(defs.get(ref.rsplit("/", 1)[-1], {}), root)
        case _:
            return schema


def branches(schema: JsonValue, root: JsonValue) -> list[JsonValue]:
    match resolve(schema, root):
        case {"anyOf": list(options)} | {"oneOf": list(options)}:
            return [branch for option in options for branch in branches(option, root)]
        case other:
            return [other]


def tagged(schema: JsonValue, tag: int | str, root: JsonValue) -> JsonValue:
    match resolve(schema, root):
        case {"oneOf": list(options)}:
            return next(
                (each for each in options if each == {"$ref": f"#/$defs/{tag}"}),
                None,
            )
        case _:
            return None


def child(branch: JsonValue, part: int | str) -> JsonValue:
    match branch, part:
        case {"items": items}, int():
            return items
        case {"properties": dict(properties)}, str() if part in properties:
            return properties[part]
        case _:
            return None


def step(schema: JsonValue, part: int | str, root: JsonValue) -> JsonValue:
    if (branch := tagged(schema, part, root)) is not None:
        return branch
    found = [each for branch in branches(schema, root) if (each := child(branch, part)) is not None]
    return found[0] if found else schema


def walked(schema: JsonValue, loc: tuple[int | str, ...]) -> JsonValue:
    here = schema
    for part in loc:
        here = step(here, part, schema)
    return resolve(here, schema)


def untagged(schema: JsonValue, loc: tuple[int | str, ...]) -> tuple[int | str, ...]:
    return tuple(part for index, part in enumerate(loc) if tagged(walked(schema, loc[:index]), part, schema) is None)


def compact(schema: JsonValue) -> JsonValue:
    match schema:
        case {"anyOf": [dict() as one, {"type": "null"}]}:
            rest = {key: value for key, value in schema.items() if key not in ("anyOf", "default", "title")}
            return compact({**one, **rest})
        case dict():
            return {
                key: compact(value)
                for key, value in schema.items()
                if key != "title" and not (key == "default" and value in (None, [], False))
            }
        case list():
            return [compact(value) for value in schema]
        case _:
            return schema
