from collections import Counter
from datetime import datetime
from pathlib import Path

from agent_skills_mcp.atlas.editing import Editor, Update
from agent_skills_mcp.atlas.ids import IdStore
from agent_skills_mcp.atlas.inventory import Reason, build_claim
from agent_skills_mcp.atlas.listing import ListingStore
from agent_skills_mcp.atlas.places import Places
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


class Tagger:
    def __init__(self, ids: IdStore, places: Places, editor: Editor, listings: ListingStore) -> None:
        self.ids = ids
        self.places = places
        self.editor = editor
        self.listings = listings

    def tag(self, root: Path, tags: list[Tag], now: datetime) -> Checked:
        source = self.places.find_source(root)
        latest = self.listings.read_latest_listing(root)
        if source is None and latest is None:
            raise NotSurveyed(root)
        files = [] if source is None else self.places.list_files(source)
        listed = {entry: entity for entity, entry, _ in files}
        blank = set[str]() if source is None else self.places.list_untagged(source)
        chosen = choose_tags(tags, blank)
        self.write_tags(root, listed, chosen, now)
        return build_checked(tags, chosen, blank, latest, self.listings.read_unopened(root))

    def write_tags(self, root: Path, listed: dict[str, EntityId], chosen: list[Tag], now: datetime) -> None:
        model = build_worker_agent()
        self.editor.apply(
            model,
            [
                Update(
                    entity=listed[each.entry],
                    add=[
                        build_claim(
                            Start.INVENTORY_REASON,
                            StringValue(value=each.reason.value),
                            self.ids.ensure_reference(model, (root / each.entry).as_uri()),
                        )
                    ],
                )
                for each in chosen
            ],
            now,
        )
