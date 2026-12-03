"""Dataset description types."""

from dataclasses import dataclass

from agent_skills_mcp.atlas.statements import RuleStatus, Transformation


@dataclass(frozen=True)
class RuleInScope:
    """A rule in force for a thing."""

    rule: str
    status: RuleStatus
    expression: str | None
    own: bool


@dataclass(frozen=True)
class DatasetSource:
    """Whole-dataset derivation."""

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
    """A dataset and its fields."""

    key: str
    names: tuple[str, ...]
    descriptions: tuple[str, ...]
    writers: tuple[str, ...]
    sources: tuple[DatasetSource, ...]
    rules: tuple[RuleInScope, ...]
    fields: tuple[DescribedField, ...]
