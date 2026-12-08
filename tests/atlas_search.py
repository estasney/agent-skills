import asyncio
from collections.abc import Sequence

from agent_skills_mcp.atlas.search import SearchEntry, SearchKind, split_name_words


class FakeThingSearch:
    """
    A ThingSearch in memory. It ranks entries by the count of query words in their text, or returns `ranked` when
    given. A delay makes each search wait, and `fail` makes each call raise.
    """

    def __init__(self, ranked: Sequence[str] | None = None, delay: float = 0.0, *, fail: bool = False) -> None:
        self.entries: dict[str, SearchEntry] = {}
        self.stamp: str | None = None
        self.queries: list[list[str]] = []
        self.ranked = ranked
        self.delay = delay
        self.fail = fail

    def check(self) -> None:
        if self.fail:
            raise ConnectionError("the search process is gone")

    async def replace(self, entries: Sequence[SearchEntry]) -> None:
        self.check()
        await self.remove([entry.key for entry in entries])
        for entry in entries:
            if entry.key in self.entries:
                raise ValueError(f"entry {entry.key} exists")
            self.entries[entry.key] = entry

    async def remove(self, keys: Sequence[str]) -> None:
        self.check()
        for key in keys:
            self.entries.pop(key, None)

    async def clear(self) -> None:
        self.check()
        self.entries.clear()
        self.stamp = None

    async def search(self, queries: Sequence[str], kinds: Sequence[SearchKind], limit: int) -> list[str]:
        self.queries.append(list(queries))
        await asyncio.sleep(self.delay)
        self.check()
        if self.ranked is not None:
            return [key for key in self.ranked if not kinds or key.split(":", 1)[0] in {kind.value for kind in kinds}][
                :limit
            ]
        words = {word for query in queries for word in split_name_words(query)}
        scored = [
            (len(words & set(split_name_words(entry.text.replace(".", " ")))), entry.key)
            for entry in self.entries.values()
            if not kinds or entry.kind in kinds
        ]
        return [key for score, key in sorted(scored, key=lambda pair: (-pair[0], pair[1])) if score][:limit]

    async def read_stamp(self) -> str | None:
        self.check()
        return self.stamp

    async def write_stamp(self, stamp: str) -> None:
        self.check()
        self.stamp = stamp

    async def aclose(self) -> None:
        pass
