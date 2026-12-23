from collections.abc import Callable

from data_atlas.chunks import ChunkStore, RangeDone, Stage
from data_atlas.database import Database
from data_atlas.decisions import Created, Decided, Decision, DecisionStore, Match, Matched, New, Resolved, item_of
from data_atlas.editing import Create, Editor, Mentions
from data_atlas.entities import BuiltIn, Entities, RemovedEntity
from data_atlas.log import UnknownEntity
from data_atlas.marks import Marked, MarkStore, NoItem, NotCommitted, NotFinished
from data_atlas.mentions import MentionStore
from data_atlas.records import EntityId, worker_agent
from data_atlas.settings import RangeSettings
from data_atlas.terms import Duplicate


class MarkOpen(ValueError):
    def __init__(self, leased: str) -> None:
        super().__init__(leased)
        self.leased = leased


class UnknownItem(LookupError):
    def __init__(self, item: str, leased: str) -> None:
        super().__init__(item, leased)
        self.item = item
        self.leased = leased


class Repeated(ValueError):
    def __init__(self, item: str) -> None:
        super().__init__(item)
        self.item = item


class CreatedInCall(ValueError):
    def __init__(self, decision: int) -> None:
        super().__init__(decision)
        self.decision = decision


type Refusal = (
    UnknownItem
    | NoItem
    | NotCommitted
    | NotFinished
    | Repeated
    | CreatedInCall
    | UnknownEntity
    | BuiltIn
    | RemovedEntity
    | Duplicate
)


class DecisionsRefused(ValueError):
    def __init__(self, failures: dict[int, Refusal]) -> None:
        super().__init__(failures)
        self.failures = failures


def once(sent: list[str], name: str) -> str:
    if sent.count(name) > 1:
        raise Repeated(name)
    return name


def chosen(known: dict[str, Marked], name: str, leased: str) -> Marked:
    if name not in known:
        raise UnknownItem(name, leased)
    return known[name]


def explained(why: Refusal, creators: dict[EntityId, int]) -> Refusal:
    match why:
        case Duplicate(entity=entity) if entity in creators:
            return CreatedInCall(creators[entity])
        case _:
            return why


class Decider:
    def __init__(
        self,
        database: Database,
        chunks: ChunkStore,
        marks: MarkStore,
        mentions: MentionStore,
        entities: Entities,
        editor: Editor,
        decisions: DecisionStore,
    ) -> None:
        self.database = database
        self.chunks = chunks
        self.marks = marks
        self.mentions = mentions
        self.entities = entities
        self.editor = editor
        self.decisions = decisions

    def resolve(self, settings: RangeSettings, leased: str, decisions: list[Decision]) -> Resolved:
        now = self.chunks.read_clock()
        found = self.chunks.held(leased, now)
        if self.chunks.resolve_committed(found.chunk):
            raise RangeDone(leased, (Stage.RESOLVE,))
        if not self.chunks.mark_committed(found.chunk):
            raise MarkOpen(leased)
        known = {f"M{each.number}": each for each in self.marks.chunk_items(found.chunk)}
        made = self.all_decided(decisions, lambda name: chosen(known, name, leased))
        self.decisions.save_decisions(found.lease, [(known[each.item].number, each.entity) for each in made])
        self.chunks.renewed(found.lease, now, settings.lease_seconds)
        return Resolved(decided=made, undecided=self.decisions.undecided(found))

    def revise(self, decisions: list[Decision]) -> list[Decided]:
        return self.all_decided(decisions, self.marks.finished)

    def decided(self, marked: Marked, decision: Decision) -> Decided:
        holders = self.mentions.holders(marked.annotations)
        match decision:
            case Matched(match=Match(entity=entity)):
                target = self.entities.changeable(entity)
                self.editor.apply(
                    worker_agent(),
                    [
                        *(Mentions(entity=holder, remove=held) for holder, held in holders.items() if holder != target),
                        Mentions(entity=target, add=marked.annotations, add_aliases=marked.quotes),
                    ],
                )
                return Decided(
                    item=f"M{marked.number}", entity=target, redirected_from=None if target == entity else entity
                )
            case Created(create=New(label=label, description=description)):
                touched = self.editor.apply(
                    worker_agent(),
                    [
                        *(Mentions(entity=holder, remove=held) for holder, held in holders.items()),
                        Create(
                            label=label,
                            description=description,
                            aliases=[each for each in marked.quotes if each != label],
                            mentions=marked.annotations,
                        ),
                    ],
                )
                return Decided(item=f"M{marked.number}", entity=touched[-1])

    def all_decided(self, decisions: list[Decision], marked: Callable[[str], Marked]) -> list[Decided]:
        sent = [item_of(each) for each in decisions]
        failures: dict[int, Refusal] = {}
        made: list[Decided] = []
        creators: dict[EntityId, int] = {}
        for index, (name, decision) in enumerate(zip(sent, decisions, strict=True)):
            try:
                with self.database.open_savepoint():
                    done = self.decided(marked(once(sent, name)), decision)
                made.append(done)
                match decision:
                    case Created():
                        creators[done.entity] = index
                    case Matched():
                        pass
            except (
                UnknownItem,
                NoItem,
                NotCommitted,
                NotFinished,
                Repeated,
                UnknownEntity,
                BuiltIn,
                RemovedEntity,
                Duplicate,
            ) as why:
                failures[index] = explained(why, creators)
        if failures:
            raise DecisionsRefused(failures)
        return made
