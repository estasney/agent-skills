"""The parts of a codebase: which part a file belongs to, and the prefixes that two parts cannot share."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import AnyStatement, PartDeclaration, prefix_holds


@dataclass(frozen=True)
class HeldPart:
    """A part of a codebase in force: the prefixes of its selected declaration and its selected description."""

    key: str
    prefixes: tuple[str, ...]
    description: str | None


@dataclass(frozen=True)
class FileContext:
    """What the source of a file and its part do: the description of its codebase, and its part, if any."""

    codebase: str
    description: str | None
    part: HeldPart | None


@dataclass(frozen=True)
class PartPicture:
    """What the atlas holds of the picture of one codebase: its selected description and its parts in force."""

    codebase: str
    description: str | None
    parts: tuple[HeldPart, ...]

    def part_of(self, path: str) -> HeldPart | None:
        """The part whose longest prefix holds the path, relative to the root of the codebase. None: no part."""
        holding = [(len(prefix), part) for part in self.parts for prefix in part.prefixes if prefix_holds(prefix, path)]
        # Two parts of one codebase never share a prefix, so the longest prefix names one part.
        return max(holding, key=lambda found: found[0])[1] if holding else None

    def context_of(self, document: str) -> FileContext | None:
        """The context of a document that is a file of this codebase. None for any other document."""
        path = document.removeprefix(f"{self.codebase}/")
        return None if path == document else FileContext(self.codebase, self.description, self.part_of(path))


def shared_prefix_problems(
    statements: Mapping[int, AnyStatement], held: Mapping[str, Sequence[HeldPart]]
) -> list[tuple[int, str]]:
    """
    By position, the problem of each part declaration that gives a prefix that another part of its codebase holds:
    a part in force, `held` by the key of its codebase, or a part that an earlier statement declares.
    """
    holders = {
        (codebase, prefix): part.key for codebase, parts in held.items() for part in parts for prefix in part.prefixes
    }
    declarations = [
        (position, statement)
        for position, statement in sorted(statements.items())
        if isinstance(statement, PartDeclaration)
    ]
    problems: list[tuple[int, str]] = []
    for position, declaration in declarations:
        part, codebase = key_of(declaration.ref), key_of(declaration.ref.container)
        # A new declaration of a part gives the part its prefixes in place of those that it held.
        holders = {held_at: key for held_at, key in holders.items() if key != part}
        taken = [
            (prefix, holders[codebase, prefix]) for prefix in declaration.prefixes if (codebase, prefix) in holders
        ]
        problems.extend(
            (position, f"the prefix {prefix!r} belongs to {other} already: one prefix belongs to one part")
            for prefix, other in taken
        )
        if not taken:
            holders |= {(codebase, prefix): part for prefix in declaration.prefixes}
    return problems
