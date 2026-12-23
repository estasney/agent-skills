from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection

from agent_skills_mcp.atlas.drafting import apply_edits
from agent_skills_mcp.atlas.editing import Update
from agent_skills_mcp.atlas.ids import ensure_references
from agent_skills_mcp.atlas.inventory import Reason, build_claim
from agent_skills_mcp.atlas.listing import read_latest_listing, read_unopened
from agent_skills_mcp.atlas.places import find_source, list_files
from agent_skills_mcp.atlas.records import Closed, EntityId, StringValue, build_worker_agent
from agent_skills_mcp.atlas.vocabulary import Start


class Tag(Closed):
    entry: str
    reason: Reason


class Checked(Closed):
    done: bool
    missing: list[str]
    extra: list[str]
    repeated: list[str]
    unopened: list[str]


class NotSurveyed(FileNotFoundError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


def list_repeated(tags: list[Tag]) -> set[str]:
    return {entry for entry, count in Counter(each.entry for each in tags).items() if count > 1}


def choose_tags(tags: list[Tag], blank: set[str]) -> list[Tag]:
    repeated = list_repeated(tags)
    return [each for each in tags if each.entry in blank and each.entry not in repeated]


def build_checked(
    tags: list[Tag], chosen: list[Tag], blank: set[str], latest: set[str] | None, unopened: list[str]
) -> Checked:
    left = blank - {each.entry for each in chosen}
    missing = sorted(left if latest is None else left & latest)
    return Checked(
        done=not missing,
        missing=missing,
        extra=sorted({each.entry for each in tags} - blank),
        repeated=sorted(list_repeated(tags)),
        unopened=unopened,
    )


def tag_entries(connection: Connection, root: Path, tags: list[Tag], now: datetime) -> Checked:
    source = find_source(connection, root)
    latest = read_latest_listing(connection, root)
    if source is None and latest is None:
        raise NotSurveyed(root)
    files = [] if source is None else list_files(connection, source)
    listed = {entry: entity for entity, entry, _ in files}
    blank = {entry for _, entry, reason in files if reason is None}
    chosen = choose_tags(tags, blank)
    write_tags(connection, root, listed, chosen, now)
    return build_checked(tags, chosen, blank, latest, read_unopened(connection, root))


def write_tags(
    connection: Connection, root: Path, listed: dict[str, EntityId], chosen: list[Tag], now: datetime
) -> None:
    model = build_worker_agent()
    materials = {each.entry: (root / each.entry).as_uri() for each in chosen}
    references = ensure_references(connection, model, list(materials.values()))
    apply_edits(
        connection,
        model,
        [
            Update(
                entity=listed[each.entry],
                add=[
                    build_claim(
                        Start.INVENTORY_REASON,
                        StringValue(value=each.reason.value),
                        references[materials[each.entry]],
                    )
                ],
            )
            for each in chosen
        ],
        now,
    )
