from collections.abc import Callable

from agent_skills_mcp.atlas.chunks import ChunkStore, RangeDone, Stage
from agent_skills_mcp.atlas.database import Database
from agent_skills_mcp.atlas.decisions import (
    Created,
    Decided,
    Decision,
    DecisionStore,
    Match,
    Matched,
    New,
    Resolved,
    get_item,
)
from agent_skills_mcp.atlas.editing import Create, Editor, Mentions
from agent_skills_mcp.atlas.entities import BuiltIn, Entities, RemovedEntity
from agent_skills_mcp.atlas.finding import RangeFinder
from agent_skills_mcp.atlas.log import UnknownEntity
from agent_skills_mcp.atlas.marks import Marked, MarkStore, NoItem, NotCommitted, NotFinished
from agent_skills_mcp.atlas.mentions import MentionStore
from agent_skills_mcp.atlas.records import EntityId, build_worker_agent
from agent_skills_mcp.atlas.settings import RangeSettings
from agent_skills_mcp.atlas.terms import Duplicate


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


def refuse_repeat(sent: list[str], name: str) -> str:
    if sent.count(name) > 1:
        raise Repeated(name)
    return name


def find_marked(known: dict[str, Marked], name: str, leased: str) -> Marked:
    if name not in known:
        raise UnknownItem(name, leased)
    return known[name]


def replace_duplicate(why: Refusal, creators: dict[EntityId, int]) -> Refusal:
    match why:
        case Duplicate(entity=entity) if entity in creators:
            return CreatedInCall(creators[entity])
        case _:
            return why


class Decider:
    def __init__(
        self,
        database: Database,
        finder: RangeFinder,
        chunks: ChunkStore,
        marks: MarkStore,
        mentions: MentionStore,
        entities: Entities,
        editor: Editor,
        decisions: DecisionStore,
    ) -> None:
        self.database = database
        self.finder = finder
        self.chunks = chunks
        self.marks = marks
        self.mentions = mentions
        self.entities = entities
        self.editor = editor
        self.decisions = decisions

    def resolve(self, settings: RangeSettings, leased: str, decisions: list[Decision]) -> Resolved:
        now = self.chunks.read_clock()
        found = self.finder.read_held(leased, now)
        match self.chunks.read_stage(found.passage.chunk):
            case Stage.DONE:
                raise RangeDone(leased, (Stage.RESOLVE,))
            case Stage.MARK:
                raise MarkOpen(leased)
            case Stage.RESOLVE:
                pass
        known = {f"M{each.number}": each for each in self.marks.read_chunk_items(found.passage.chunk)}
        made = self.apply_decisions(decisions, lambda name: find_marked(known, name, leased))
        self.decisions.save_decisions(found.lease, [(known[each.item].number, each.entity) for each in made])
        self.chunks.renew_lease(found.lease, settings.compute_lease_end(now))
        return Resolved(decided=made, undecided=self.decisions.list_undecided(found))

    def revise(self, decisions: list[Decision]) -> list[Decided]:
        return self.apply_decisions(decisions, self.marks.read_finished_item)

    def apply_decision(self, marked: Marked, decision: Decision) -> Decided:
        holders = self.mentions.find_holders(marked.annotations)
        match decision:
            case Matched(match=Match(entity=entity)):
                target = self.entities.require_changeable(entity)
                self.editor.apply(
                    build_worker_agent(),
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
                    build_worker_agent(),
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

    def apply_decisions(self, decisions: list[Decision], marked: Callable[[str], Marked]) -> list[Decided]:
        sent = [get_item(each) for each in decisions]
        failures: dict[int, Refusal] = {}
        made: list[Decided] = []
        creators: dict[EntityId, int] = {}
        for index, (name, decision) in enumerate(zip(sent, decisions, strict=True)):
            try:
                with self.database.open_savepoint():
                    done = self.apply_decision(marked(refuse_repeat(sent, name)), decision)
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
                failures[index] = replace_duplicate(why, creators)
        if failures:
            raise DecisionsRefused(failures)
        return made
