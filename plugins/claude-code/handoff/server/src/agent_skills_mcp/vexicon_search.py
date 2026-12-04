import json
from collections.abc import Mapping, Sequence
from contextlib import suppress
from itertools import batched

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from mcp.types import TextContent

from agent_skills_mcp.atlas.search import SearchEntry, ThingKind, entry_id
from agent_skills_mcp.models.settings import UserSettings, VexiconPaths
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.vexicon import VexiconCommand, vexicon_command


def metadata_lines(text: str) -> list[dict[str, object]]:
    """
    The metadata of each record in a vexicon result. A record prints one `field: value` line per field at the
    start of a line, and its metadata as one JSON object; nested records and text with line breaks are indented.
    """
    return [json.loads(line.removeprefix("metadata: ")) for line in text.splitlines() if line.startswith("metadata: {")]


class VexiconThingSearch:
    """
    A ThingSearch in one space of a vexicon process, which this adapter starts on its first call and keeps
    running. Each entry has the thing's key, kind and system as metadata. The space metadata holds the stamp.
    Without an embedding model, the space uses Chroma's default.
    """

    def __init__(self, command: VexiconCommand, embedding_repo_id: str | None, space: str = "atlas-things") -> None:
        self.client = Client(
            StdioTransport(command=command.command, args=list(command.args), env=dict(command.env), keep_alive=True)
        )
        self.embedding_repo_id = embedding_repo_id
        self.space = space

    async def call(self, tool: str, arguments: Mapping[str, object]) -> str:
        async with self.client:
            result = await self.client.call_tool(tool, dict(arguments))
        texts: list[str] = []
        for content in result.content:
            match content:
                case TextContent(text=text):
                    texts.append(text)
                case _:
                    pass
        return "\n".join(texts)

    async def replace(self, entries: Sequence[SearchEntry]) -> None:
        await self.remove([entry.key for entry in entries])
        for chunk in batched(entries, 200):
            await self.call(
                "add_entries",
                {
                    "space": self.space,
                    "entries": [
                        {
                            "id": entry_id(entry.key),
                            "text": entry.text,
                            "meta": {
                                "key": entry.key,
                                "kind": entry.kind.value,
                                **({} if entry.system is None else {"system": entry.system}),
                            },
                        }
                        for entry in chunk
                    ],
                },
            )

    async def remove(self, keys: Sequence[str]) -> None:
        for chunk in batched(keys, 200):
            await self.call("delete_entries", {"space": self.space, "ids": [entry_id(key) for key in chunk]})

    async def clear(self) -> None:
        with suppress(ToolError):
            await self.call("delete_space", {"space": self.space})
        model = {} if self.embedding_repo_id is None else {"embedding_repo_id": self.embedding_repo_id}
        if self.embedding_repo_id is not None:
            await self.call("download_embedding_model", {"repo_id": self.embedding_repo_id})
        await self.call(
            "create_space",
            {
                "space": self.space,
                "readme": "One entry per declared thing of the data atlas, built from its claims in force. "
                "The atlas server owns this space: it rebuilds it from the atlas database.",
                **model,
            },
        )

    async def search(self, queries: Sequence[str], kinds: Sequence[ThingKind], limit: int) -> list[str]:
        where = {"where": {"kind": {"$in": [kind.value for kind in kinds]}}} if kinds else {}
        found = await self.call("search", {"space": self.space, "queries": list(queries), "limit": limit, **where})
        return [str(metadata["key"]) for metadata in metadata_lines(found) if "key" in metadata]

    async def read_stamp(self) -> str | None:
        """None when the space is missing or has no stamp."""
        try:
            described = await self.call("describe_space", {"space": self.space, "sample_size": 1})
        except ToolError:
            return None
        stamps = [metadata["atlas_stamp"] for metadata in metadata_lines(described) if "atlas_stamp" in metadata]
        return next((str(stamp) for stamp in stamps), None)

    async def write_stamp(self, stamp: str) -> None:
        await self.call("update_space", {"space": self.space, "metadata": {"atlas_stamp": stamp}})

    async def aclose(self) -> None:
        await self.client.close()


def vexicon_thing_search(settings: ServerSettings, user_settings: UserSettings) -> VexiconThingSearch | None:
    """A vexicon process, if the user allows vexicon and the server pins a release. It starts on first use."""
    if not (user_settings.vexicon and settings.vexicon_requirement):
        return None
    # Its own store: the proxy of the vexicon tool group can run another process on the shared store.
    store = settings.data_dir / "atlas-search"
    paths = VexiconPaths(
        requirement=settings.vexicon_requirement, chroma=str(store / "chroma"), index_db=str(store / "hybrid.db")
    )
    command = vexicon_command(settings.vexicon_requirement, paths, user_settings)
    return VexiconThingSearch(command, user_settings.embedding_repo_id)
