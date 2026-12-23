from functools import cache

from sqlalchemy import Nullable, Select, and_, func, select
from sqlalchemy.orm import aliased

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.vocabulary import Start


@cache
def build_current_files_select() -> Select[str, str, str | None, int | None, int]:
    kind, content = aliased(orm.Current), aliased(orm.Current)
    has_content = and_(
        content.subject == kind.subject,
        content.property == Start.CONTENT_HASH.value,
        content.value_type == "string",
    )
    return (
        select(
            kind.subject,
            content.value,
            Nullable(orm.Label.label),
            Nullable(orm.ListedText.text),
            func.max(build_number_order(content.statement)),
        )
        .join(content, has_content)
        .outerjoin(orm.Label, orm.Label.entity == kind.subject)
        .outerjoin(orm.ListedText, and_(orm.ListedText.file == kind.subject, orm.ListedText.version == content.value))
        .where(
            kind.property == Start.INSTANCE_OF.value,
            kind.value_type == "entity",
            kind.value == Start.FILE.value,
        )
        .group_by(kind.subject)
        .order_by(build_number_order(kind.subject))
    )
