"""What the index knows of one dataset: the values that `index.describe_dataset` returns and the rendering shows."""

from dataclasses import dataclass

from agent_skills_mcp.atlas.statements import RuleStatus, Transformation


@dataclass(frozen=True)
class RuleInScope:
    """
    A rule in force for a thing. `expression` is None if no declaration in force gives the rule one. `own` is true
    if the scopes that decide its status are on the thing or on one of its containers, and false if the rule reaches
    the thing through its sources.
    """

    rule: str
    status: RuleStatus
    expression: str | None
    own: bool


@dataclass(frozen=True)
class DatasetSource:
    """A derivation of a whole dataset: a source that supplies its rows or decides which rows it holds."""

    source: str
    transformation: Transformation
    expression: str | None


@dataclass(frozen=True)
class DescribedField:
    key: str
    data_types: tuple[str, ...]
    names: tuple[str, ...]
    descriptions: tuple[str, ...]


@dataclass(frozen=True)
class DescribedDataset:
    """What the atlas knows of a dataset and its fields from every source except the rendering of the dataset itself."""

    key: str
    names: tuple[str, ...]
    descriptions: tuple[str, ...]
    writers: tuple[str, ...]
    sources: tuple[DatasetSource, ...]
    rules: tuple[RuleInScope, ...]
    fields: tuple[DescribedField, ...]
