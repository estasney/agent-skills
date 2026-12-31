import json
import re
import unicodedata
from dataclasses import dataclass
from typing import NewType

NormalizedName = NewType("NormalizedName", str)


def normalize_name(text: str) -> NormalizedName:
    """Case and extra white space do not count."""
    return NormalizedName(" ".join(unicodedata.normalize("NFKC", text).casefold().split()))


def split_trigrams(name: NormalizedName) -> str:
    """A JSON array, cut as PostgreSQL's pg_trgm cuts them. The database calls it in the triggers and in the search."""
    return json.dumps(
        sorted(
            {
                padded[at : at + 3]
                for word in re.findall(r"[^\W_]+", name)
                for padded in [f"  {word} "]
                for at in range(len(padded) - 2)
            }
        )
    )


@dataclass(frozen=True)
class NormalizedLabelAndDescription:
    label: NormalizedName
    description: NormalizedName
