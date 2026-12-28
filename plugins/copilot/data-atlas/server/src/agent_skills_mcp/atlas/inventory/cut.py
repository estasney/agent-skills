from agent_skills_mcp.atlas.tables.files import Content
from agent_skills_mcp.atlas.tables.ranges import Range


def cut_text_into_ranges(content: Content, size: int) -> list[Range]:
    """The ranges that cover the whole text of a content. A range has at most `size` code points."""
    text = content.text
    ranges: list[Range] = []
    start = 0
    while start < len(text):
        stop = min(start + size, len(text))
        if stop < len(text) and (line_end := text.rfind("\n", start, stop)) >= 0:
            stop = line_end + 1
        ranges.append(Range(content=content, start=start, line=text.count("\n", 0, start) + 1))
        start = stop
    return ranges
