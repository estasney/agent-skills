"""What the index knows of one dataset."""

from dataclasses import dataclass

from agent_skills_mcp.atlas.statements import RuleStatus, Transformation


@dataclass(frozen=True)
class RuleInScope:
    """A rule in force. `expression` None if undeclared. `own`: decided on the thing or a container."""

    rule: str
    status: RuleStatus
    expression: str | None
    own: bool


@dataclass(frozen=True)
class DatasetSource:
    """A source of a whole dataset."""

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
    """A dataset and its fields, without its own rendering."""

    key: str
    names: tuple[str, ...]
    descriptions: tuple[str, ...]
    writers: tuple[str, ...]
    sources: tuple[DatasetSource, ...]
    rules: tuple[RuleInScope, ...]
    fields: tuple[DescribedField, ...]
