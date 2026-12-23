from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import Connection

from agent_skills_mcp.atlas.mentions import list_annotations
from agent_skills_mcp.atlas.records import Body, Claim, EntityId, Statement
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.terms import list_aliases, read_descriptions, read_labels


@dataclass(frozen=True)
class Holding:
    entity: EntityId
    label: str | None
    description: str | None
    aliases: list[str]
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


def build_empty_holding(entity: EntityId) -> Holding:
    return Holding(entity=entity, label=None, description=None, aliases=[], statements=[], mentions=[])


def read_holdings(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, Holding]:
    labels = read_labels(connection, entities)
    descriptions = read_descriptions(connection, entities)
    aliases = list_aliases(connection, entities)
    statements = list_statements(connection, entities)
    mentions = list_annotations(connection, entities)
    return {
        entity: Holding(
            entity=entity,
            label=labels.get(entity),
            description=descriptions.get(entity),
            aliases=aliases[entity],
            statements=statements[entity],
            mentions=mentions[entity],
        )
        for entity in entities
    }


def change_holding(holding: Holding, body: Body) -> Holding:
    aliases = {*holding.aliases}.difference(body.aliases_removed).union(body.aliases_added)
    mentions = {*holding.mentions}.difference(body.mentions_removed).union(body.mentions_added)
    removed = set(body.removed)
    return Holding(
        entity=holding.entity,
        label=body.label if body.set_label else holding.label,
        description=body.description if body.set_description else holding.description,
        aliases=sorted(aliases),
        statements=[*(each for each in holding.statements if each.id not in removed), *body.added],
        mentions=sorted(mentions),
    )
