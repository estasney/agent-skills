from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Annotated

from pydantic import AfterValidator, Field

from agent_skills_mcp.atlas.agent_sql import SqlParameter
from agent_skills_mcp.atlas.base import Text
from agent_skills_mcp.atlas.ledger import LeaseId
from agent_skills_mcp.models.base import parse_slug
from agent_skills_mcp.models.names import Slug


def parse_absolute_path(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("must be an absolute path")
    return path


def parse_pattern(pattern: str) -> str:
    parts = PurePosixPath(pattern).parts
    if not parts or PurePosixPath(pattern).is_absolute() or ".." in parts:
        raise ValueError("must be a glob pattern relative to the root, without '..'")
    return pattern


AbsolutePath = Annotated[Path, AfterValidator(parse_absolute_path)]
AtlasDir = Annotated[
    AbsolutePath,
    Field(description="Absolute path of the atlas directory. It is a git repository of its own."),
]
GlobPattern = Annotated[str, AfterValidator(parse_pattern)]
AgentName = Annotated[Slug, AfterValidator(parse_slug), Field(description="Your agent name, such as atlas-extractor.")]
ModelName = Annotated[Text, Field(description="The model you run on, such as haiku.")]
SubmittedTaskId = Annotated[LeaseId, Field(description="The task id that your atlas_claim_task call printed.")]
ThingKey = Annotated[
    str,
    Field(
        min_length=1,
        description="The key of one thing as atlas_find returns it: its kind, a colon and its path, "
        "such as field:crm/public/customer/email.",
    ),
]
QueryParameters = Annotated[
    Mapping[str, SqlParameter],
    Field(
        default_factory=dict,
        description='The value of each :name of the statement, by name, such as {"key": "dataset:shop/crm/customer"}.',
    ),
]
