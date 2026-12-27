from collections.abc import Sequence

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from uncalled_for import CallArgument

from agent_skills_mcp.atlas.deps.ranges import RangeToMarkDep
from agent_skills_mcp.atlas.recognition.directives import Directive, find_directive_places
from agent_skills_mcp.atlas.recognition.marks import Mark
from agent_skills_mcp.atlas.tables.ranges import Range

sent_directives = CallArgument("directives")


def parse_marks(directives: Sequence[Directive] = sent_directives, known: Range = RangeToMarkDep) -> list[Mark]:
    """
    The mark of each directive, in the text of the range.
    A directive that matches no place or more than one place stops the call. The error names each such directive.
    """
    marks: list[Mark] = []
    refused: list[str] = []
    for directive in directives:
        match find_directive_places(known.text, directive):
            case []:
                refused.append(f"{directive.root} is not found in the range. A directive must match exactly one place")
            case [place]:
                marks.append(Mark(place=place))
            case _:
                refused.append(f"{directive.root} is ambiguous. Add a prefix or a suffix so that it matches one place")
    if refused:
        raise ToolError("\n".join(refused))
    return marks


RangeMarksDep = Depends(parse_marks)
