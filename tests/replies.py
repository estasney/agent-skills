from collections.abc import Iterable

from mcp.types import ContentBlock, TextContent


def read_block(block: ContentBlock) -> str | None:
    match block:
        case TextContent(text=text):
            return text
        case _:
            return None


def join_text(content: Iterable[ContentBlock]) -> str:
    return " ".join(text for block in content if (text := read_block(block)) is not None)
