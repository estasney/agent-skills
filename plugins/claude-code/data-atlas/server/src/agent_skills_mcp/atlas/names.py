import json
import re
import unicodedata
from dataclasses import dataclass
from typing import NewType

NormalizedName = NewType("NormalizedName", str)


def normalize_name(text: str) -> NormalizedName:
    """Case and extra white space do not count."""
    return NormalizedName(" ".join(unicodedata.normalize("NFKC", text).casefold().split()))


def split_trigrams(name: NormalizedName) -> set[str]:
    """Cut as PostgreSQL's pg_trgm cuts them."""
    return {
        padded[at : at + 3]
        for word in re.findall(r"[^\W_]+", name)
        for padded in [f"  {word} "]
        for at in range(len(padded) - 2)
    }


def split_trigrams_as_json(name: NormalizedName) -> str:
    """The triggers of the database call it for each new name."""
    return json.dumps(sorted(split_trigrams(name)))


@dataclass(frozen=True)
class NormalizedPair:
    label: NormalizedName
    description: NormalizedName
