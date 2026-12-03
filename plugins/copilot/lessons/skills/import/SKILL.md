---
name: import
description: Bulk-load entries into a vexicon space using HybridClient.
---
Write a one-off conversion script in the scratchpad and run it with the pinned vexicon release. The script talks to the same databases as the MCP server, so what it writes is what later searches find.

Call the `get_settings` tool first. Its `vexicon` field gives the release (`requirement`) and the database paths (`chroma`, `index_db`), and `settings.device` gives the device.

## Before writing the script

1. Resolve the target space with `vexicon_describe_space`. If it does not exist, ask the user for its readme and embedding model rather than inventing them, download the model with `vexicon_download_embedding_model`, then create the space with `vexicon_create_space`. The library only loads models already on disk.
2. Note `embedding_max_tokens` from the space. Each entry's text must fit in half of it; longer text is truncated silently when embedded. Split or summarize the source accordingly.
3. Decide the ID scheme up front. IDs are kebab-case mnemonics, unique within the space, and a batch with an ID that already exists is rejected whole. Derive IDs from the source so a rerun collides instead of duplicating.

## The script

Pure conversion first, one `add_entries` call at the end. Parse the source into `NewEntry` objects, which validate the ID pattern, then write them in one batch so a failure leaves the space untouched.

Write it to a file named `import.py` in the scratchpad with your file tool:

```python
from pathlib import Path

from vexicon import Device, HybridClient, NewEntry

SPACE = "..."
SOURCE = Path(r"...")


def entries_from(source: Path) -> list[NewEntry]:
    # Read the source, split it into units, and return one NewEntry per unit.
    # id: kebab-case, derived from the source. meta: scalars or lists of scalars.
    ...


with HybridClient(
    Path(r"<vexicon.chroma>"),
    Path(r"<vexicon.index_db>"),
    device=Device("<settings.device>"),
) as client:
    entries = entries_from(SOURCE)
    client.add_entries(SPACE, entries)
    print(f"added {len(entries)} entries to {SPACE}")
```

```powershell
uv run --no-project --with "<vexicon.requirement>" python "<import.py>"
```

Replace `<import.py>` with the full path of the file you wrote. Replace each other `<...>` with the value from `get_settings`.

`meta` values must be str, int, float, bool, or lists of those. `created_at` is set by the library; do not put it in `meta`. The keys `readme`, `embedding_repo_id`, and `embedding_max_tokens` are reserved on spaces, not entries.

Errors to expect: `DuplicateEntryIdsError` when IDs repeat in the batch, `EntriesExistError` listing the IDs already stored, and `SpaceNotIndexedError` when the space name is wrong. Fix the conversion and rerun rather than catching them.

## After the import

The running MCP server keeps its own copy of Chroma in memory and does not see the new entries until it reloads, which happens after its idle timeout or when the user restarts the session. Verify with `vexicon_describe_space` or `vexicon_search` after that.

Any text below names the source, the space, or narrows what to import.

---
The text the user wrote with the request, if any.
---
