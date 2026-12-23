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
