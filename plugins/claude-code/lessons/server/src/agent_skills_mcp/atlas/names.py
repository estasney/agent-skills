from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


class AtlasModel(BaseModel):
    """Atlas records are values: immutable, and a key that the model does not know is an error."""

    model_config = ConfigDict(extra="forbid", frozen=True)


type Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
"""Free text that holds at least one character that is not whitespace."""

type Name = Annotated[str, StringConstraints(min_length=1)]
"""A name as the catalog spells it. Case and quoting are kept exactly."""

type SystemCode = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")]
"""The key every record uses for a system. The names people use for it are in system statements."""

type ConceptName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
"""Lowercase words joined by hyphens. Names entities, attributes, populations, value domains, metrics and processes."""

type ObjectId = Annotated[str, StringConstraints(pattern=r"^o-[0-9a-f]{16}$")]
"""Stable id of a physical object. It does not change when the object is renamed."""

type ClaimId = Annotated[str, StringConstraints(pattern=r"^c-[0-9a-f]{16}$")]
"""Id of a claim, computed from its statement and evidence."""

type TaskId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
"""Id of a ledger task. It is also the file name of the records the task writes."""
