from collections.abc import Sequence


def settle_pairs[Pair](changes: Sequence[tuple[Pair, bool]]) -> tuple[list[Pair], list[Pair]]:
    removed = dict.fromkeys(pair for pair, is_added in changes if not is_added)
    added = [pair for pair, is_added in dict(changes).items() if is_added]
    return list(removed), added
