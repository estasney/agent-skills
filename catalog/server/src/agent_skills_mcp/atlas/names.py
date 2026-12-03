import re
from typing import Annotated, NewType

from pydantic import AfterValidator, StringConstraints

ThingKey = NewType("ThingKey", str)
TermName = NewType("TermName", str)
ClaimId = NewType("ClaimId", str)
WriterName = NewType("WriterName", str)


def thing_key(*names: str) -> ThingKey:
    """Join the names that lead to a thing, from its outermost container to the thing itself."""
    if not names:
        raise ValueError("a thing key needs at least one name")
    return parse_thing_key("/".join(name.replace("%", "%25").replace("/", "%2F") for name in names))


def container_of(key: ThingKey) -> ThingKey | None:
    container, separator, _ = key.rpartition("/")
    return ThingKey(container) if separator else None


def parse_thing_key(value: str) -> ThingKey:
    if any(not name or name != name.strip() for name in value.split("/")):
        raise ValueError("must be names joined by '/', each one non-empty with no space at either end")
    return ThingKey(value)


def parse_term_name(value: str) -> TermName:
    if re.fullmatch(r"[a-z][a-z0-9_]*", value) is None:
        raise ValueError("must be lowercase words joined by '_', such as derived_from")
    return TermName(value)


def parse_claim_id(value: str) -> ClaimId:
    if re.fullmatch(r"c-[0-9a-f]{16}", value) is None:
        raise ValueError("must be 'c-' and 16 hexadecimal digits")
    return ClaimId(value)


def parse_writer_name(value: str) -> WriterName:
    if re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", value) is None:
        raise ValueError("must be lowercase words joined by '-', because it becomes a file name")
    return WriterName(value)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ParsedThingKey = Annotated[ThingKey, AfterValidator(parse_thing_key)]
ParsedTermName = Annotated[TermName, AfterValidator(parse_term_name)]
ParsedClaimId = Annotated[ClaimId, AfterValidator(parse_claim_id)]
ParsedWriterName = Annotated[WriterName, AfterValidator(parse_writer_name)]
