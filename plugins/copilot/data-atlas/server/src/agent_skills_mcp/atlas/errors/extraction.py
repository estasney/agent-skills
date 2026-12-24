from collections.abc import Sequence
from pathlib import Path

from agent_skills_mcp.atlas.errors.base import ArgumentRefused
from agent_skills_mcp.atlas.models.extraction import Stage
from agent_skills_mcp.atlas.models.ids import Letter


class RangeRefused(ArgumentRefused):
    def __init__(self, wrong: str, accepted: str) -> None:
        super().__init__("range", wrong, accepted)


class UnknownRange(RangeRefused):
    def __init__(self, leased: int) -> None:
        super().__init__(
            f"{Letter.RANGE.format_id(leased)} is not a range that lease_range returned",
            "an R id that lease_range returned",
        )


class LeaseEnded(RangeRefused):
    def __init__(self, leased: int, seconds: float) -> None:
        super().__init__(
            f"The lease on {Letter.RANGE.format_id(leased)} ended {seconds:.0f} seconds ago",
            "the R id of a lease that has not ended. Call lease_range for new work",
        )


class FileMissing(RangeRefused):
    def __init__(self, path: Path, leased: int) -> None:
        super().__init__(
            f"{path} is gone since {Letter.RANGE.format_id(leased)} was leased",
            "a range whose file on disk has the bytes that were read",
        )


class FileChanged(RangeRefused):
    def __init__(self, path: Path, leased: int) -> None:
        super().__init__(
            f"The bytes of {path} changed since {Letter.RANGE.format_id(leased)} was leased",
            "a range whose file on disk has the bytes that were read",
        )


class FileUnreadable(RangeRefused):
    def __init__(self, path: Path) -> None:
        super().__init__(
            f"{path} is there, but this server cannot read it",
            "it again after this server can read the file",
        )


class MarkClosed(RangeRefused):
    def __init__(self, leased: int) -> None:
        super().__init__(
            f"The mark stage of {Letter.RANGE.format_id(leased)} is committed. It takes no more marks",
            "a range whose mark stage is not committed",
        )


class MarkOpen(RangeRefused):
    def __init__(self, leased: int) -> None:
        super().__init__(
            f"The mark stage of {Letter.RANGE.format_id(leased)} is not committed. Commit it before you resolve",
            "a range whose mark stage is committed",
        )


class ResolveClosed(RangeRefused):
    def __init__(self, leased: int) -> None:
        super().__init__(
            f"{Letter.RANGE.format_id(leased)} is done. Its {Stage.RESOLVE} stage is committed",
            "a range that is not done. Call lease_range for new work",
        )


class RangeDone(RangeRefused):
    def __init__(self, leased: int) -> None:
        super().__init__(
            f"{Letter.RANGE.format_id(leased)} is done. Its {Stage.MARK} and {Stage.RESOLVE} stages are committed",
            "a range that is not done. Call lease_range for new work",
        )


class Undecided(RangeRefused):
    def __init__(self, leased: int, items: Sequence[int]) -> None:
        super().__init__(
            f"This lease has no decision for {', '.join(Letter.ITEM.format_id(each) for each in items)} "
            f"of {Letter.RANGE.format_id(leased)}",
            "commit again after every item of the range has a decision",
        )


class DirectiveRefused(ArgumentRefused):
    def __init__(self, wrong: str) -> None:
        super().__init__(
            "directives",
            wrong,
            "text directives in the form `text=[prefix-,]start[,end][,-suffix]` "
            "that each match exactly one place in the range",
        )


class NoTextPrefix(DirectiveRefused):
    def __init__(self) -> None:
        super().__init__("It does not start with 'text='")


class UnencodedCharacters(DirectiveRefused):
    def __init__(self, characters: Sequence[str]) -> None:
        super().__init__(f"Percent-encode the characters {characters}")


class TooManyTerms(DirectiveRefused):
    def __init__(self) -> None:
        super().__init__("It has more than four terms")


class NoStartTerm(DirectiveRefused):
    def __init__(self) -> None:
        super().__init__("It has no start term")


class TooManyMiddleTerms(DirectiveRefused):
    def __init__(self) -> None:
        super().__init__("It has more than two terms between prefix and suffix")


class EmptyTerm(DirectiveRefused):
    def __init__(self) -> None:
        super().__init__("A term is empty")


class UnencodedHyphen(DirectiveRefused):
    def __init__(self, term: str) -> None:
        super().__init__(f"The term {term!r} has an unencoded '-'")


class UndecodableTerm(DirectiveRefused):
    def __init__(self, term: str) -> None:
        super().__init__(f"The term {term!r} does not percent-decode to UTF-8")


class EdgeSpace(DirectiveRefused):
    def __init__(self) -> None:
        super().__init__(
            "Its text begins or ends with white space. Mark the name without it. Put the space in the prefix or suffix"
        )


class Unmatched(DirectiveRefused):
    def __init__(self) -> None:
        super().__init__("It matches no text")


class MatchedTwice(DirectiveRefused):
    def __init__(self, places: int) -> None:
        super().__init__(f"It matches {places} places")


class DecisionRefused(ArgumentRefused):
    def __init__(self, wrong: str, accepted: str) -> None:
        super().__init__("decisions", wrong, accepted)


class UnknownItem(DecisionRefused):
    def __init__(self, item: int, leased: int) -> None:
        super().__init__(
            f"{Letter.ITEM.format_id(item)} is not an item of {Letter.RANGE.format_id(leased)}",
            "an M id of an item of this range",
        )


class NoItem(DecisionRefused):
    def __init__(self, item: int) -> None:
        super().__init__(
            f"{Letter.ITEM.format_id(item)} is not an item in the database", "an M id of an item of a finished range"
        )


class NotCommitted(DecisionRefused):
    def __init__(self, item: int) -> None:
        super().__init__(
            f"{Letter.ITEM.format_id(item)} comes from a mark stage that was not committed",
            "an M id of an item of a finished range",
        )


class NotFinished(DecisionRefused):
    def __init__(self, item: int) -> None:
        name = Letter.ITEM.format_id(item)
        super().__init__(
            f"The range of {name} is not finished. {name} is decided with resolve under its lease",
            "resolve for this decision",
        )


class Repeated(DecisionRefused):
    def __init__(self, item: int) -> None:
        super().__init__(
            f"{Letter.ITEM.format_id(item)} has more than one decision in this call",
            "one decision per item in a call",
        )


class UnknownMatch(DecisionRefused):
    def __init__(self, entity: int) -> None:
        super().__init__(
            f"{Letter.ENTITY.format_id(entity)} is not an entity in the database",
            "the id of an entity such as a candidate",
        )


class EntityExists(DecisionRefused):
    def __init__(self, entity: int) -> None:
        held = Letter.ENTITY.format_id(entity)
        super().__init__(
            f"{held} already has this label and description",
            f'a match on {held}. Send {{"match":{{"item":…,"entity":"{held}"}}}}. '
            "Or use a create whose label or description tells the new entity apart",
        )


class CreatedInCall(DecisionRefused):
    def __init__(self, decision: int) -> None:
        super().__init__(
            f"decisions[{decision}] in this call creates an entity with this label and description",
            "one create for that entity in this call and match its id in a later call. "
            "Or use a create whose label or description tells the new entity apart",
        )
