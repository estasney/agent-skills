from agent_skills_mcp.atlas.tables.files import Content
from agent_skills_mcp.atlas.tables.ranges import Range


def cut_text_into_ranges(content: Content, size: int) -> list[Range]:
    """
    The ranges that cover the whole text of a content. This is the one function that makes ranges.
    The first range starts at 0. Each next range starts where the range before it ends.
    A range ends at its last line end within the size. A longer line is cut at the size.
    A range stores only its start, so the function gives the starts. An empty text has no ranges.
    """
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
