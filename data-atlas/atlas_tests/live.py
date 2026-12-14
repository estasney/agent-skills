import shutil
from pathlib import Path

from data_atlas.answer import Answer, answer
from data_atlas.store import Workspace

ASK = "What tables do we get revenue excluding tax from?"


def live(tmp_path: Path) -> Workspace:
    shutil.copytree(Path(__file__).parent / "fixtures" / "wwi-live-5" / ".atlas", tmp_path / ".atlas")
    return Workspace(tmp_path / ".atlas")


def blocks(found: Answer) -> list[list[str]]:
    return [
        [line.strip() for line in block.splitlines() if line.strip()]
        for block in found.text.split("\n\n")
        if block.strip()
    ]


def block(found: Answer, table: str) -> list[str]:
    match [lines for lines in blocks(found) if table in lines[0]]:
        case [lines]:
            return lines
        case many:
            raise AssertionError((table, len(many), found.text))


def unlinked(line: str) -> bool:
    return "no source links it" in line.lower()


def staging_gap(found: Answer) -> list[str]:
    return [gap for gap in found.missing if "Integration.Sale_Staging" in gap]


def staging_questions(found: Answer) -> list[str]:
    return [ask for ask in found.questions if "Integration.Sale_Staging" in ask]


def ask(workspace: Workspace, subject: str, view: str) -> Answer:
    return answer(workspace, subject, view)
