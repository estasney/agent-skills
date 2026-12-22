import json

from pydantic import BaseModel, ConfigDict, JsonValue
from pydantic_core import ErrorDetails


class Problem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    sent: str
    wrong: str
    accepted: str

    def line(self, verb: str = "sent") -> str:
        return f"- {self.name}: {verb} {self.sent}. Problem: {self.wrong}. Accepted: {self.accepted}."


def counted(problems: int) -> str:
    match problems:
        case 1:
            return "1 problem"
        case _:
            return f"{problems} problems"


class Problems(Exception):
    def __init__(self, problems: list[Problem]) -> None:
        self.problems = problems
        super().__init__(
            "\n".join(
                [
                    f"Refused; nothing changed. {counted(len(problems))}, one per line:",
                    *(each.line() for each in problems),
                ]
            )
        )


def shown(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 120 else f"{text[:119]}…"


def segment(part: int | str) -> str:
    match part:
        case int():
            return f"[{part}]"
        case str():
            return f".{part}"


def located(loc: tuple[int | str, ...]) -> str:
    return "".join(segment(part) for part in loc).lstrip(".") or "arguments"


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


def invalid(error: ErrorDetails, schema: JsonValue) -> Problem:
    loc = tuple(error["loc"])
    match error["type"]:
        case "missing" | "missing_argument" | "missing_keyword_only_argument" | "missing_positional_only_argument":
            sent, accepted = "nothing", described(walked(schema, loc), schema)
        case "extra_forbidden" | "unexpected_keyword_argument" | "unexpected_positional_argument":
            sent, accepted = shown(error["input"]), field_names(walked(schema, loc[:-1]))
        case _:
            sent, accepted = shown(error["input"]), described(walked(schema, loc), schema)
    return Problem(
        name=located(untagged(schema, loc)),
        sent=sent,
        wrong=error["msg"].removeprefix("Value error, "),
        accepted=accepted,
    )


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
