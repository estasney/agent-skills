from collections import Counter
from pathlib import Path

from agent_skills_mcp.atlas.editing import Editor, Update
from agent_skills_mcp.atlas.inventory import Reason, build_claim
from agent_skills_mcp.atlas.listing import ListingStore
from agent_skills_mcp.atlas.log import Log
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.records import Closed, StringValue, build_worker_agent
from agent_skills_mcp.atlas.vocabulary import Start


class Tag(Closed):
    entry: str
    reason: Reason


class Checked(Closed):
    done: bool
    missing: list[str]
    extra: list[str]
    repeated: list[str]


class NotSurveyed(FileNotFoundError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


class Tagger:
    def __init__(self, log: Log, places: Places, editor: Editor, listings: ListingStore) -> None:
        self.log = log
        self.places = places
        self.editor = editor
        self.listings = listings

    def tag(self, root: Path, tags: list[Tag]) -> Checked:
        model = build_worker_agent()
        source = self.places.find_source(root)
        if source is None:
            raise NotSurveyed(root)
        listed = {entry: entity for entity, entry, _ in self.places.list_files(source)}
        blank = self.places.list_untagged(source)
        times = Counter(each.entry for each in tags)
        filled = [each for each in tags if each.entry in blank and times[each.entry] == 1]
        self.editor.apply(
            model,
            [
                Update(
                    entity=listed[each.entry],
                    add=[
                        build_claim(
                            Start.INVENTORY_REASON,
                            StringValue(value=each.reason.value),
                            self.log.ensure_reference(model, (root / each.entry).as_uri()),
                        )
                    ],
                )
                for each in filled
            ],
        )
        left = blank - {each.entry for each in filled}
        latest = self.listings.read_latest_listing(root)
        missing = sorted(left if latest is None else left & latest)
        return Checked(
            done=not missing,
            missing=missing,
            extra=sorted({each.entry for each in tags} - blank),
            repeated=sorted(entry for entry, count in times.items() if count > 1),
        )
