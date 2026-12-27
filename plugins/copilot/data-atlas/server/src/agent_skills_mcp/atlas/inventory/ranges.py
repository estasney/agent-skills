from agent_skills_mcp.atlas.inventory.files import FileContent
from agent_skills_mcp.atlas.tables.entities import File
from agent_skills_mcp.atlas.tables.ranges import Range


def cut_text_into_ranges(file: File, content: FileContent, size: int) -> list[Range]:
    """
    Ranges of the file that cover the text of a content. Each one ends at its last line end within the size.
    A longer line is cut at the size. A content that is not text has no ranges.
    """
    if content.text is None:
        return []
    text = content.text
    ranges: list[Range] = []
    start = 0
    while start < len(text):
        stop = min(start + size, len(text))
        if stop < len(text) and (line_end := text.rfind("\n", start, stop)) >= 0:
            stop = line_end + 1
        line = text.count("\n", 0, start) + 1
        ranges.append(Range(file=file, hash=content.hash, start=start, line=line, text=text[start:stop]))
        start = stop
    return ranges
