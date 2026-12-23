from typing import Annotated

from pydantic import Field

from data_atlas.editing import Editor, changed
from data_atlas.entities import BuiltIn, Entities, RemovedEntity
from data_atlas.log import Log, UnknownEntity, now
from data_atlas.mentions import MentionStore
from data_atlas.places import Places
from data_atlas.records import Agent, Body, Claim, Closed, EntityId, ItemId, worker_agent
from data_atlas.statements import StatementStore
from data_atlas.terms import TermStore


class Merge(Closed):
    entities: Annotated[frozenset[ItemId], Field(min_length=2, max_length=2)]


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

    def mergeable(self, entity: ItemId) -> EntityId:
        target = self.entities.changeable(entity)
        if self.places.inventoried(target):
            raise Inventoried(target)
        return target

    def merge_all(self, entities: list[ItemId]) -> EntityId:
        targets: list[EntityId] = []
        failures: dict[int, Barred] = {}
        for index, entity in enumerate(entities):
            try:
                targets.append(self.mergeable(entity))
            except (UnknownEntity, BuiltIn, RemovedEntity, Inventoried) as why:
                failures[index] = why
        if failures:
            raise MergeRefused(failures)
        if len(set(targets)) == 1:
            raise SameEntity(targets[0])
        return self.merge(worker_agent(), Merge(entities=frozenset(targets)))

    def merge(self, agent: Agent, edit: Merge) -> EntityId:
        at = now()
        kept, gone = sorted(edit.entities, key=lambda each: int(each[1:]))
        self.entities.matchable(kept)
        self.entities.matchable(gone)
        for entity in (kept, gone):
            if self.places.inventoried(entity):
                raise Inventoried(entity)
        label, description = self.terms.label(kept), self.terms.description(kept)
        gone_label, gone_description = self.terms.label(gone), self.terms.description(gone)
        new_label = gone_label if label is None else label
        new_description = gone_description if description is None else description
        if (new_label, new_description) != (label, description):
            self.terms.unique(new_label, new_description, {kept, gone})
        held = {statement.id: statement for statement in self.statements.statements(kept)}
        moved = [
            Claim(property=each.property, value=each.value, references=each.references)
            for each in self.statements.statements(gone)
        ]
        kept_names = {*self.terms.aliases(kept), new_label}
        gone_mentions = self.mentions.mentions(gone)
        descriptions = self.terms.descriptions(gone)
        names = {*self.terms.aliases(gone), *([gone_label] if gone_label is not None else [])}
        self.log.record(
            agent,
            at,
            gone,
            Body(
                set_label=gone_label is not None,
                set_description=gone_description is not None,
                aliases_removed=self.terms.aliases(gone),
                redirect=kept,
                removed=[statement.id for statement in self.statements.statements(gone)],
                mentions_removed=gone_mentions,
            ),
        )
        body = self.editor.merged(kept, moved, [], held).model_copy(
            update={
                "label": new_label,
                "set_label": new_label != label,
                "description": new_description,
                "set_description": new_description != description,
                "aliases_added": sorted(names - kept_names),
                "mentions_added": gone_mentions,
            }
        )
        if changed(body):
            self.log.record(agent, at, kept, body)
        known = self.terms.descriptions(kept)
        if carried := [each for each in descriptions if each not in known]:
            for each in [*carried, new_description]:
                self.log.record(agent, at, kept, Body(description=each, set_description=True))
        return kept
