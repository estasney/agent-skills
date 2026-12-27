import re
import unicodedata
from dataclasses import dataclass


def fold_name(text: str) -> str:
    """The form in which two names are equal. Case and extra white space do not count."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def split_trigrams(key: str) -> set[str]:
    """The pieces of three characters in each word of a folded name, cut as PostgreSQL's pg_trgm cuts them."""
    return {
        padded[at : at + 3]
        for word in re.findall(r"[^\W_]+", key)
        for padded in [f"  {word} "]
        for at in range(len(padded) - 2)
    }


@dataclass(frozen=True)
class FoldedPair:
    """The folded label and the folded description of an entity. No two entities have the same pair."""

    label: str
    description: str
