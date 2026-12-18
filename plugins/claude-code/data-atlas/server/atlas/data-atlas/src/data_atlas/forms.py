import os
import re
import unicodedata
from collections.abc import Callable, Sequence
from functools import cache
from typing import Literal, Protocol, cast

import pyuca


class Tokenizer(Protocol):
    def tokens(self, value: str) -> Sequence[str]: ...


class Identifier:
    def tokens(self, value: str) -> Sequence[str]:
        split = re.sub(r"(?<=[^\W_])(?=[A-Z][a-z])|(?<=[a-z0-9])(?=[A-Z])", " ", value)
        return re.findall(r"[^\W_]+", split)


def tokenizers() -> dict[str, Tokenizer]:
    return {"identifier": Identifier()}


def levels() -> dict[str, int]:
    return {"primary": 1, "secondary": 2, "tertiary": 3}


def tokenizer_name() -> str:
    found = os.environ.get("DATA_ATLAS_TOKENIZER", "identifier")
    if found not in tokenizers():
        raise ValueError(f"DATA_ATLAS_TOKENIZER must be one of {sorted(tokenizers())}, not {found!r}")
    return found


def strength() -> Literal["primary", "secondary", "tertiary"]:
    match os.environ.get("DATA_ATLAS_COLLATION_STRENGTH", "secondary"):
        case "primary" | "secondary" | "tertiary" as found:
            return found
        case other:
            raise ValueError(f"DATA_ATLAS_COLLATION_STRENGTH must be one of {sorted(levels())}, not {other!r}")


def signature() -> str:
    return f"{tokenizer_name()} {strength()}"


@cache
def sort_key() -> Callable[[str], tuple[int, ...]]:
    return cast("Callable[[str], tuple[int, ...]]", pyuca.Collator().sort_key)


def collation_key(token: str, level: int) -> str:
    kept: list[int] = []
    zeros = 0
    for weight in sort_key()(token):
        if weight == 0:
            zeros += 1
            if zeros == level:
                break
        kept.append(weight)
    return "".join(f"{weight:04x}" for weight in kept)


def tokens(value: str) -> Sequence[str]:
    return tokenizers()[tokenizer_name()].tokens(value)


def form(value: str) -> str:
    level = levels()[strength()]
    return " ".join(collation_key(token, level) for token in tokens(value))


def caseless(value: str) -> str:
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", value).casefold())


def words(value: str) -> str:
    return " ".join(caseless(token) for token in tokens(value))
