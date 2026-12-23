from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from pydantic import Field

from agent_skills_mcp.atlas.editing import Editor, has_changes
from agent_skills_mcp.atlas.entities import BuiltIn, Entities, RemovedEntity
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.log import Log, read_current_time
from agent_skills_mcp.atlas.mentions import MentionStore
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.records import Agent, Body, Claim, Closed, EntityId, ItemId, Statement, build_worker_agent
from agent_skills_mcp.atlas.statements import StatementStore
from agent_skills_mcp.atlas.terms import TermStore


class Merge(Closed):
    entities: Annotated[frozenset[ItemId], Field(min_length=2)]


class Inventoried(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


type Barred = UnknownEntity | BuiltIn | RemovedEntity | Inventoried


class MergeRefused(ValueError):
    def __init__(self, failures: dict[int, Barred]) -> None:
        super().__init__(failures)
        self.failures = failures


class SameEntity(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(entity)
        self.entity = entity


@dataclass(frozen=True)
class Holding:
    entity: EntityId
    label: str | None
    description: str | None
    aliases: list[str]
    descriptions: list[str]
    statements: list[Statement]
    mentions: list[int]

    def list_names(self) -> list[str]:
        return [*([self.label] if self.label is not None else []), *self.aliases]

    def list_claims(self) -> list[Claim]:
        return [Claim(property=each.property, value=each.value, references=each.references) for each in self.statements]

    def build_removal(self, kept: EntityId) -> Body:
        return Body(
            set_label=self.label is not None,
            set_description=self.description is not None,
            aliases_removed=self.aliases,
            redirect=kept,
            removed=[each.id for each in self.statements],
            mentions_removed=self.mentions,
        )


def find_first(values: Iterable[str | None]) -> str | None:
    return next((each for each in values if each is not None), None)


class Merger:
    def __init__(
        self,
        log: Log,
        statements: StatementStore,
        terms: TermStore,
        mentions: MentionStore,
        entities: Entities,
        places: Places,
        editor: Editor,
    ) -> None:
        self.log = log
        self.statements = statements
        self.terms = terms
        self.mentions = mentions
        self.entities = entities
        self.places = places
        self.editor = editor

    def require_mergeable(self, entity: ItemId) -> EntityId:
        target = self.entities.require_changeable(entity)
        self.check_mergeable(target)
        return target

    def merge_all(self, entities: list[ItemId]) -> EntityId:
        targets: list[EntityId] = []
        failures: dict[int, Barred] = {}
        for index, entity in enumerate(entities):
            try:
                targets.append(self.require_mergeable(entity))
            except (UnknownEntity, BuiltIn, RemovedEntity, Inventoried) as why:
                failures[index] = why
        if failures:
            raise MergeRefused(failures)
        if len(set(targets)) == 1:
            raise SameEntity(targets[0])
        return self.merge(build_worker_agent(), Merge(entities=frozenset(targets)))

    def check_mergeable(self, entity: EntityId) -> None:
        self.entities.check_matchable(entity)
        if self.places.is_inventoried(entity):
            raise Inventoried(entity)

    def read_holding(self, entity: EntityId) -> Holding:
        return Holding(
            entity=entity,
            label=self.terms.read_label(entity),
            description=self.terms.read_description(entity),
            aliases=self.terms.list_aliases(entity),
            descriptions=self.terms.list_descriptions(entity),
            statements=self.statements.list_statements(entity),
            mentions=self.mentions.list_annotations(entity),
        )

    def build_gain(self, kept: Holding, gone: list[Holding], label: str | None, description: str | None) -> Body:
        return self.editor.merge_claims(
            kept.entity,
            [claim for each in gone for claim in each.list_claims()],
            [],
            {each.id: each for each in kept.statements},
        ).model_copy(
            update={
                "label": label,
                "set_label": label != kept.label,
                "description": description,
                "set_description": description != kept.description,
                "aliases_added": sorted({name for each in gone for name in each.list_names()} - {*kept.aliases, label}),
                "mentions_added": sorted(mention for each in gone for mention in each.mentions),
            }
        )

    def merge(self, agent: Agent, edit: Merge) -> EntityId:
        at = read_current_time()
        ids = sorted(edit.entities, key=lambda each: int(each[1:]))
        for entity in ids:
            self.check_mergeable(entity)
        held = [self.read_holding(entity) for entity in ids]
        kept, *gone = held
        label, description = find_first(each.label for each in held), find_first(each.description for each in held)
        if (label, description) != (kept.label, kept.description):
            self.terms.check_unique(label, description, set(ids))
        for each in gone:
            self.log.record_change(agent, at, each.entity, each.build_removal(kept.entity))
        gain = self.build_gain(kept, gone, label, description)
        if has_changes(gain):
            self.log.record_change(agent, at, kept.entity, gain)
        self.carry_descriptions(agent, at, kept.entity, [text for each in gone for text in each.descriptions])
        return kept.entity

    def carry_descriptions(self, agent: Agent, at: datetime, kept: EntityId, descriptions: list[str]) -> None:
        known = self.terms.list_descriptions(kept)
        current = self.terms.read_description(kept)
        if carried := [each for each in dict.fromkeys(descriptions) if each not in known]:
            for each in [*carried, current]:
                self.log.record_change(agent, at, kept, Body(description=each, set_description=True))
