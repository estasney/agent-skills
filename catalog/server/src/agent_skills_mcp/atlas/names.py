import re
import unicodedata
from dataclasses import dataclass
from typing import NewType

NormalizedName = NewType("NormalizedName", str)


def normalize_name(text: str) -> NormalizedName:
    """The form in which two names are equal. Case and extra white space do not count."""
    return NormalizedName(" ".join(unicodedata.normalize("NFKC", text).casefold().split()))


def split_trigrams(name: NormalizedName) -> set[str]:
    """The pieces of three characters in each word of a normalized name, cut as PostgreSQL's pg_trgm cuts them."""
    return {
        padded[at : at + 3]
        for word in re.findall(r"[^\W_]+", name)
        for padded in [f"  {word} "]
        for at in range(len(padded) - 2)
    }


@dataclass(frozen=True)
class NormalizedPair:
    """The normalized label and the normalized description of an entity."""

    label: NormalizedName
    description: NormalizedName
