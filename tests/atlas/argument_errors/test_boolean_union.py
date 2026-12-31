from typing import Annotated, Literal

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from agent_skills_mcp.atlas.argument_errors.middleware import RewritePydanticErrors
from tests.conftest import run


class WholeList(BaseModel):
    parts: list[str] | None = Field(min_length=1, description="the parts of the list, or null for a list with no part")
    whole: Literal[True]


class PartialList(BaseModel):
    parts: list[str] = Field(min_length=1, description="the parts that the list has so far")
    whole: Literal[False]


def read_whole(sent: Annotated[WholeList | PartialList, Field(discriminator="whole")]) -> bool:
    return sent.whole


def refuse(sent: dict[str, object]) -> str:
    """The text of the refusal of one call whose argument is a union with a boolean discriminator."""

    async def once() -> str:
        server = FastMCP("union")
        server.add_middleware(RewritePydanticErrors(server))
        server.tool(read_whole)
        async with Client(server) as client:
            with pytest.raises(ToolError) as refused:
                await client.call_tool("read_whole", {"sent": sent})
            return str(refused.value)

    return run(once())


def test_a_boolean_tag_gets_the_lines_of_its_shape_and_the_place_does_not_show_the_tag() -> None:
    """
    Arrange: a tool whose argument is a union of two shapes, and the boolean `whole` selects the shape.
    Act: send an empty list with `whole` true, then null with `whole` false.
    Assert: each line has the place without the tag and the description of the shape that `whole` selects.
    """
    assert refuse({"parts": [], "whole": True}) == (
        "sent.parts: List should have at least 1 item after validation, not 0. "
        "Accepted: the parts of the list, or null for a list with no part"
    )
    assert refuse({"parts": None, "whole": False}) == (
        "sent.parts is null. Input should be a valid list. Accepted: the parts that the list has so far"
    )


def test_a_missing_boolean_tag_and_a_tag_of_another_type_get_one_line_with_true_and_false() -> None:
    """
    Arrange: the same tool.
    Act: send no `whole`, then the text `true` for `whole`.
    Assert: each call gets one line that names the accepted values without quotes. The sent text has quotes.
    """
    assert refuse({"parts": ["a"]}) == "sent.whole is missing. It must be false or true"
    assert refuse({"parts": ["a"], "whole": "true"}) == 'sent.whole is "true". It must be false or true'
