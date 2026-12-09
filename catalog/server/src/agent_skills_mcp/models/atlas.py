from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Annotated

from pydantic import AfterValidator, Field

from agent_skills_mcp.atlas.agent_sql import SqlParameter
from agent_skills_mcp.atlas.base import Text
from agent_skills_mcp.atlas.ledger import LeaseId, TaskId
from agent_skills_mcp.atlas.refs import key_of, parse_key
from agent_skills_mcp.models.base import parse_slug
from agent_skills_mcp.models.names import Slug


def parse_absolute_path(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("must be an absolute path")
    return path


def parse_pattern(pattern: str) -> str:
    parts = PurePosixPath(pattern).parts
    if not parts or PurePosixPath(pattern).is_absolute() or ".." in parts:
        raise ValueError("must be relative to the root, without '..'")
    return pattern


def parse_repo_file(path: str) -> str:
    if any(char in path for char in "*?"):
        raise ValueError("must name one file: no wildcard")
    return parse_pattern(path)


AbsolutePath = Annotated[Path, AfterValidator(parse_absolute_path)]
ProjectId = Annotated[str, Field(min_length=1, description="The project id that atlas_locate returned.")]
AnyProjectId = Annotated[
    str | None,
    Field(
        min_length=1,
        description="The project id that atlas_locate returned. Optional: the answer does not depend on it, but an id "
        "that the store does not know is refused.",
    ),
]
GlobPattern = Annotated[str, AfterValidator(parse_pattern)]
RepoFile = Annotated[
    str,
    AfterValidator(parse_repo_file),
    Field(description="The path of one file, relative to the repository's directory, such as etl/load_orders.sql."),
]
AgentName = Annotated[Slug, AfterValidator(parse_slug), Field(description="Your agent name, such as atlas-extractor.")]
ModelName = Annotated[Text, Field(description="The model you run on, such as haiku.")]
SubmittedTaskId = Annotated[LeaseId, Field(description="The task id that your atlas_claim_task call printed.")]
FailedTaskId = Annotated[TaskId, Field(ge=1, description="A task id that atlas_progress lists on a failed task.")]


def key_in_its_form(key: str) -> str:
    """
    The key of an open element in the one form of its kind name and name. Any other key stays as written: a key of
    a known kind is in its form already, and a key that does not parse names no thing, which the lookup says.
    """
    try:
        return key_of(parse_key(key))
    except ValueError:
        return key


ThingKey = Annotated[
    str,
    AfterValidator(key_in_its_form),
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
