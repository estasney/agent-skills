import re
import unicodedata
from typing import Annotated

from pydantic import AfterValidator


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def is_word_start(previous: str, current: str, following: str) -> bool:
    return current.isupper() and (
        previous.islower() or previous.isdigit() or (previous.isupper() and following.islower())
    )


def split_words(name: str) -> list[str]:
    parts: list[str] = []
    for run in re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", name)):
        cuts = [
            index
            for index in range(1, len(run))
            if is_word_start(run[index - 1], run[index], run[index + 1 : index + 2])
        ]
        parts += [run[start:end] for start, end in zip([0, *cuts], [*cuts, len(run)], strict=True)]
    return [found for part in parts if (found := normalize(part))]


def normalize_words(name: str) -> str:
    return " ".join(split_words(name)) or normalize(name)


def split_trigrams(key: str) -> set[str]:
    padded = [f"  {word} " for word in re.findall(r"[^\W_]+", key)]
    return {word[at : at + 3] for word in padded for at in range(len(word) - 2)}


def refuse_blank(text: str) -> str:
    if not normalize(text):
        raise ValueError("it must have a character that is not white space")
    return text


Text = Annotated[str, AfterValidator(refuse_blank)]
