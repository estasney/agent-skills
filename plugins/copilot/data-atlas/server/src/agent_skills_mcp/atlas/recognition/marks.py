import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.names import NormalizedName, normalize_name
from agent_skills_mcp.atlas.recognition.directives import Directive
from agent_skills_mcp.atlas.tables.base import range_id_column
from agent_skills_mcp.atlas.tables.ranges import Range


@dataclass(frozen=True)
class Mark:
    """
    One place where a text has a name.
    `start` and `stop` count code points from the start of the text of the content.
    """

    normalized_name: NormalizedName
    start: int
    stop: int


def find_marks(range_text: str, range_start: int, directive: Directive) -> list[Mark]:
    """The mark at each place where the directive matches the text of a range."""
    terms = directive.terms
    after_prefix = "" if terms.prefix is None else f"(?<={re.escape(terms.prefix)})"
    through_end = "" if terms.end is None else f".*?{re.escape(terms.end)}"
    before_suffix = "" if terms.suffix is None else f"(?={re.escape(terms.suffix)})"
    pattern = f"{after_prefix}{re.escape(terms.start)}{through_end}{before_suffix}"
    return [
        Mark(
            normalized_name=normalize_name(found.group()),
            start=range_start + found.start(),
            stop=range_start + found.end(),
        )
        for found in re.finditer(pattern, range_text, re.DOTALL)
    ]


def store_marks(session: Session, known_range: Range, verified_marks: Sequence[Mark]) -> None:
    """
    Store each mark as a quote of the mention of its name.
    All marks of one name in a range are one mention. A mark that the range already has changes nothing.
    """
    rows = [{"range_id": known_range.id, **asdict(mark)} for mark in verified_marks]
    of_range = bindparam("range_id", type_=range_id_column)
    # SQLAlchemy refuses an empty list of rows.
    if rows:
        session.execute(
            text("""
                INSERT INTO mention (range_id, normalized_name) VALUES (:range_id, :normalized_name)
                ON CONFLICT (range_id, normalized_name) DO NOTHING
            """).bindparams(of_range),
            rows,
        )
        session.execute(
            text("""
                INSERT INTO quote (mention_id, start, stop)
                VALUES ((SELECT id FROM mention WHERE range_id = :range_id AND normalized_name = :normalized_name), :start, :stop)
                ON CONFLICT (mention_id, start) DO NOTHING
            """).bindparams(of_range),
            rows,
        )
