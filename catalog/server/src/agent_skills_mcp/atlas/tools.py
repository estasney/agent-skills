from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session, sessionmaker

from agent_skills_mcp.atlas import models
from agent_skills_mcp.atlas.deps import GetSessionmakerDep, GetSettingsDep, GetWriteSessionmakerDep
from agent_skills_mcp.atlas.directives import Directive
from agent_skills_mcp.atlas.entities import (
    change_entity,
    merge_entities_into_lowest_id,
    read_entities,
    read_entity_mentions,
    search_entities_by_name,
)
from agent_skills_mcp.atlas.extraction import (
    commit_range_stage,
    count_ranges_by_state,
    lease_next_range,
    mark_names,
    resolve_items,
    revise_done_items,
)
from agent_skills_mcp.atlas.inventory import survey_location, tag_files
from agent_skills_mcp.atlas.settings import Settings

SentEntities = Annotated[
    list[models.EntityId], Field(min_length=1, description="ids of entities in the database, such as Q12")
]


def list_inventory(
    location: models.FolderLocation,
    settings: Settings = GetSettingsDep,
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.InventorySurvey:
    """
    Add the files at a location to the inventory.
    The reply lists in `untagged` the entries that have no reason yet.
    Call it again to pick up new and changed files.
    A changed file gets new ranges to mark and its old mentions stay.
    A file that is gone or ignored keeps its records and is no longer listed.
    The reply names in `unopened` each file that this server cannot open.
    Open the file or put it in `.gitignore`, then call it again.
    """
    with sessions.begin() as session:
        return survey_location(session, settings, location)


def tag_inventory(
    location: Annotated[models.FolderLocation, Field(description="a location that list_inventory has surveyed")],
    tags: Annotated[list[models.FileTag], Field(min_length=1, description="one tag per entry")],
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.TagsChecked:
    """
    Give inventory entries their reasons.
    The reply lists in `untagged` the entries that still need a reason.
    It names in `unknown` each entry that the last survey of this location did not list.
    """
    with sessions.begin() as session:
        return tag_files(session, location, tags)


def lease_range(
    settings: Settings = GetSettingsDep,
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.LeasedRange | models.NothingLeft:
    """
    Lease the next range of text that needs work.
    The reply has the R id of the range and its stage.
    It also has the absolute path of the file, the line where the range starts, and the text.
    The text is the one that the last survey read.
    The items are the ones that have no decision yet.
    The lease is the permission to write to the range.
    Each successful call on the range renews the lease.
    The reply says `nothing_left` when no range is left.
    """
    with sessions.begin() as session:
        return lease_next_range(session, settings)


def mark(
    range: models.LeasedRangeId,
    directives: Annotated[
        list[Directive],
        Field(
            min_length=1,
            description="text directives in the form `text=[prefix-,]start[,end][,-suffix]` "
            "that each match exactly one place in the range.\n"
            "Percent-encode the characters `%` `-` and `,` in each term.\n"
            "Other characters may stay as they are.\n"
            "Add a prefix or a suffix to tell occurrences apart.\n"
            "The marked text does not begin or end with white space.\n"
            "That white space goes in the prefix or the suffix.",
        ),
    ],
    settings: Settings = GetSettingsDep,
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.NamesMarked | models.LeaseEnded:
    """
    Mark names in the text of a leased range.
    The reply has one M item per name with its quotes and its candidate entities.
    It names in `unmatched` each directive that matches no place or more than one place, and marks the others.
    Call it again to mark more names.
    The reply says `lease_ended` when the lease ended, and then nothing is marked.
    """
    with sessions.begin() as session:
        return mark_names(session, settings, range, directives)


def commit(
    range: models.LeasedRangeId,
    settings: Settings = GetSettingsDep,
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.StageCommitted | models.ItemsUndecided | models.LeaseEnded:
    """
    Close the current stage of a range.
    At the mark stage its marks become the items to resolve.
    At the resolve stage the range is done.
    At the resolve stage the reply lists in `undecided` each item with no decision, and then nothing changes.
    When a lease ends before the commit, the next lease continues that stage.
    The entities and mentions already stored stay.
    The reply says `lease_ended` when the lease ended, and then nothing changes.
    """
    with sessions.begin() as session:
        return commit_range_stage(session, settings, range)


def resolve(
    range: models.LeasedRangeId,
    decisions: Annotated[
        list[models.Decision],
        Field(
            min_length=1,
            description="decisions on items of this range.\n"
            "A decision with `entity` matches an entity that exists.\n"
            "A decision with `label` and `description` creates an entity.",
        ),
    ],
    settings: Settings = GetSettingsDep,
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.ItemsResolved | models.LeaseEnded:
    """
    Decide which entity each item of a range is.
    A create whose label and description equal those of an entity matches that entity.
    A match on a merged id matches the entity it was merged into.
    The reply lists the items that are still undecided.
    Call it again to decide more items or to change a decision.
    The reply says `lease_ended` when the lease ended, and then nothing is decided.
    """
    with sessions.begin() as session:
        return resolve_items(session, settings, range, decisions)


def revise(
    decisions: Annotated[
        list[models.Decision], Field(min_length=1, description="decisions on items of finished ranges")
    ],
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.Results[models.ItemDecided]:
    """
    Change the decision on an item of a finished range.
    It needs no lease.
    """
    with sessions.begin() as session:
        return models.Results(result=revise_done_items(session, decisions))


def count_ranges(
    sessions: sessionmaker[Session] = GetSessionmakerDep,
) -> models.RangeCounts:
    """
    Count the ranges of the listed files in each state.
    A range is held while an agent has its lease.
    """
    with sessions.begin() as session:
        return count_ranges_by_state(session)


def search_entities(
    search: Annotated[models.NonEmptyText, Field(description="the name to look for")],
    settings: Settings = GetSettingsDep,
    sessions: sessionmaker[Session] = GetSessionmakerDep,
) -> models.Results[models.SearchHit]:
    """
    Find entities by name.
    Each result has its id, label and description.
    Its `match` is the label or alias that was found.
    A search that equals a label or an alias returns only the entities with that name.
    Case and extra white space do not count.
    Any other search returns similar names.
    """
    with sessions.begin() as session:
        return models.Results(result=search_entities_by_name(session, settings, search))


def get_entities(
    entities: SentEntities,
    sessions: sessionmaker[Session] = GetSessionmakerDep,
) -> models.Results[models.FoundEntity]:
    """
    Return the label, the description and the aliases of each entity.
    A merged id returns the entity it was merged into.
    """
    with sessions.begin() as session:
        return models.Results(result=read_entities(session, entities))


def get_mentions(
    entities: SentEntities,
    sessions: sessionmaker[Session] = GetSessionmakerDep,
) -> models.Results[models.EntityMention]:
    """
    List each place where the entities are mentioned.
    A mention has the file, the line and the exact quote.
    Its item is the id that revise takes.
    A merged id returns the mentions of the entity it was merged into.
    """
    with sessions.begin() as session:
        return models.Results(result=read_entity_mentions(session, entities))


def merge_entities(
    entities: Annotated[list[models.EntityId], Field(min_length=2, description="ids of different entities")],
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.FoundEntity:
    """
    Merge entities that are the same thing.
    The entity with the lowest id is kept and every other id leads to it.
    The kept entity gets the mentions and the aliases of the others.
    A file in the inventory cannot be merged.
    """
    with sessions.begin() as session:
        return merge_entities_into_lowest_id(session, entities)


def edit_entity(
    entity: Annotated[models.EntityId, Field(description="the id of the entity to edit")],
    change: Annotated[models.Change, Field(description="a new label, a new description, or aliases to add")],
    sessions: sessionmaker[Session] = GetWriteSessionmakerDep,
) -> models.FoundEntity:
    """
    Change the label or the description of an entity, or add aliases.
    A file in the inventory takes new aliases only.
    """
    with sessions.begin() as session:
        return change_entity(session, entity, change)
