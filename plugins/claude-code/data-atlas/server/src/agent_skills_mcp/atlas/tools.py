from typing import Annotated

from pydantic import Field
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.deps import GetSettingsDep, KnownEntitiesDep, KnownRangeDep, SessionDep
from agent_skills_mcp.atlas.directives import Directive
from agent_skills_mcp.atlas.entities import (
    change_entity,
    merge_entities_into_lowest_id,
    read_entity_mentions,
    search_entities_by_name,
)
from agent_skills_mcp.atlas.extraction import (
    commit_range_stage,
    list_ranges_by_stage,
    mark_names,
    read_range_work,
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
    session: Session = SessionDep,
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
    survey = survey_location(session, settings, location)
    session.commit()
    return survey


def tag_inventory(
    location: Annotated[models.FolderLocation, Field(description="a location that list_inventory has surveyed")],
    tags: Annotated[list[models.FileTag], Field(min_length=1, description="one tag per entry")],
    session: Session = SessionDep,
) -> models.TagsChecked:
    """
    Give inventory entries their reasons.
    The reply lists in `untagged` the entries that still need a reason.
    It names in `unknown` each entry that the last survey of this location did not list.
    """
    checked = tag_files(session, location, tags)
    session.commit()
    return checked


def list_ranges(
    session: Session = SessionDep,
) -> models.RangesListed:
    """
    List the ranges of the listed files that have work.
    The reply has the R ids that wait for marks in `to_mark` and the R ids that wait for decisions in `to_resolve`.
    It has the number of ranges that are done.
    """
    return list_ranges_by_stage(session)


def read_range(
    range: models.ListedRangeId,
    known: tables.Range = KnownRangeDep,
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> models.RangeWork:
    """
    Read one range of text and its work.
    The reply has the stage of the range.
    It also has the absolute path of the file, the line where the range starts, and the text.
    The text is the one that the last survey read.
    The items are the ones that have no decision yet.
    """
    return read_range_work(session, settings, known)


def mark(
    range: models.ListedRangeId,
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
    known: tables.Range = KnownRangeDep,
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> models.NamesMarked:
    """
    Mark names in the text of a range at the mark stage.
    The reply has one M item per name with its quotes and its candidate entities.
    It names in `unmatched` each directive that matches no place or more than one place, and marks the others.
    Call it again to mark more names.
    A mark that the range already has stays as it is.
    """
    marked = mark_names(session, settings, known, directives)
    session.commit()
    return marked


def commit(
    range: models.ListedRangeId,
    known: tables.Range = KnownRangeDep,
    session: Session = SessionDep,
) -> models.StageCommitted | models.ItemsUndecided:
    """
    Close the current stage of a range.
    At the mark stage its marks become the items to resolve.
    At the resolve stage the range is done.
    At the resolve stage the reply lists in `undecided` each item with no decision, and then nothing changes.
    """
    committed = commit_range_stage(known)
    session.commit()
    return committed


def resolve(
    range: models.ListedRangeId,
    decisions: Annotated[
        list[models.Decision],
        Field(
            min_length=1,
            description="decisions on items of this range.\n"
            "A decision with `entity` matches an entity that exists.\n"
            "A decision with `label` and `description` creates an entity.",
        ),
    ],
    known: tables.Range = KnownRangeDep,
    session: Session = SessionDep,
) -> models.ItemsResolved:
    """
    Decide which entity each item of a range at the resolve stage is.
    A create whose label and description equal those of an entity matches that entity.
    A match on a merged id matches the entity it was merged into.
    The reply lists the items that are still undecided.
    Call it again to decide more items or to change a decision.
    """
    resolved = resolve_items(session, known, decisions)
    session.commit()
    return resolved


def revise(
    decisions: Annotated[
        list[models.Decision], Field(min_length=1, description="decisions on items of finished ranges")
    ],
    session: Session = SessionDep,
) -> models.Results[models.ItemDecided]:
    """
    Change the decision on an item of a finished range.
    """
    decided = revise_done_items(session, decisions)
    session.commit()
    return models.Results(result=decided)


def search_entities(
    search: Annotated[models.NonEmptyText, Field(description="the name to look for")],
    settings: Settings = GetSettingsDep,
    session: Session = SessionDep,
) -> models.Results[models.SearchHit]:
    """
    Find entities by name.
    Each result has its id, label and description.
    Its `match` is the label or alias that was found.
    A search that equals a label or an alias returns only the entities with that name.
    Case and extra white space do not count.
    Any other search returns similar names.
    """
    return models.Results(result=search_entities_by_name(session, settings, search))


def get_entities(
    entities: SentEntities,
    known: list[tables.Entity] = KnownEntitiesDep,
) -> models.Results[models.FoundEntity]:
    """
    Return the label, the description, the aliases and the linked files of each entity.
    A merged id returns the entity it was merged into.
    """
    return models.Results(result=[models.FoundEntity.model_validate(entity, from_attributes=True) for entity in known])


def get_mentions(
    entities: SentEntities,
    known: list[tables.Entity] = KnownEntitiesDep,
    session: Session = SessionDep,
) -> models.Results[models.EntityMention]:
    """
    List each place where the entities are mentioned.
    A mention has the file, the line and the exact quote.
    Its item is the id that revise takes.
    A merged id returns the mentions of the entity it was merged into.
    """
    return models.Results(result=read_entity_mentions(session, known))


def merge_entities(
    entities: Annotated[list[models.EntityId], Field(min_length=2, description="ids of different entities")],
    known: list[tables.Entity] = KnownEntitiesDep,
    session: Session = SessionDep,
) -> models.FoundEntity:
    """
    Merge entities that are the same thing.
    The entity with the lowest id is kept and every other id leads to it.
    The kept entity gets the mentions, the aliases and the linked files of the others.
    """
    kept = merge_entities_into_lowest_id(session, known)
    session.commit()
    return kept


def edit_entity(
    entity: Annotated[models.EntityId, Field(description="the id of the entity to edit")],
    change: Annotated[
        models.Change,
        Field(description="a new label, a new description, aliases to add, files to link, or files to unlink"),
    ],
    session: Session = SessionDep,
) -> models.FoundEntity:
    """
    Change the label or the description of an entity, add aliases, or link and unlink files of the inventory.
    Link a file when the entity is that file or the file is the document about the entity.
    """
    edited = change_entity(session, entity, change)
    session.commit()
    return edited
