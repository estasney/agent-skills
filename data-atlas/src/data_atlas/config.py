import os
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    range_max: Annotated[int, Field(gt=0)]
    batch_size: Annotated[int, Field(gt=0)]
    lease_seconds: Annotated[float, Field(gt=0)]
    max_attempts: Annotated[int, Field(gt=0)]
    max_restarts: Annotated[int, Field(gt=0)]
    restart_seconds: Annotated[float, Field(gt=0)]
    page_size: Annotated[int, Field(gt=0)]
    max_candidates: Annotated[int, Field(ge=0)]
    contexts_per_item: Annotated[int, Field(ge=0)]
    context_chars: Annotated[int, Field(ge=0)]
    scope_picker: str
    launcher: str


def settings() -> Settings:
    found = os.environ.get
    return Settings(
        range_max=int(found("DATA_ATLAS_RANGE_MAX", "20000")),
        batch_size=int(found("DATA_ATLAS_BATCH_SIZE", "20")),
        lease_seconds=float(found("DATA_ATLAS_LEASE_SECONDS", "600")),
        max_attempts=int(found("DATA_ATLAS_MAX_ATTEMPTS", "3")),
        max_restarts=int(found("DATA_ATLAS_MAX_RESTARTS", "3")),
        restart_seconds=float(found("DATA_ATLAS_RESTART_SECONDS", "300")),
        page_size=int(found("DATA_ATLAS_PAGE_SIZE", "100")),
        max_candidates=int(found("DATA_ATLAS_MAX_CANDIDATES", "5")),
        contexts_per_item=int(found("DATA_ATLAS_CONTEXTS_PER_ITEM", "3")),
        context_chars=int(found("DATA_ATLAS_CONTEXT_CHARS", "300")),
        scope_picker=found("DATA_ATLAS_SCOPE_PICKER", "most_open"),
        launcher=found("DATA_ATLAS_LAUNCHER", "claude_code"),
    )
