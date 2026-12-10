"""
The survey of a codebase: what its stored text shows before the readers start. Its folders with their files, the
held datasets and concepts that its text names, the other codebases that name the same datasets, and its parts.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from agent_skills_mcp.atlas.parts import PartPicture
from agent_skills_mcp.atlas.units import numbered_lines


@dataclass(frozen=True)
class SurveyedFile:
    """A stored file of the codebase: its path below the root, its count of lines and its stored summary."""

    path: str
    lines: int
    summary: str | None


@dataclass(frozen=True)
class SurveyedFolder:
    """A folder that holds stored files, `.` for the root, with its files in path order."""

    folder: str
    files: tuple[SurveyedFile, ...]

    @property
    def lines(self) -> int:
        return sum(found.lines for found in self.files)

    @property
    def languages(self) -> tuple[str, ...]:
        """The suffixes of its files without the dot, most files first; a file without a suffix by its name."""
        counts: defaultdict[str, int] = defaultdict(int)
        for found in self.files:
            name = PurePosixPath(found.path)
            counts[name.suffix.removeprefix(".").casefold() or name.name] += 1
        return tuple(sorted(counts, key=lambda language: (-counts[language], language)))


@dataclass(frozen=True)
class NamedThing:
    """A held thing that the text of the codebase names, with the count of the files that name it."""

    key: str
    files: int


@dataclass(frozen=True)
class SharingCodebase:
    """Another codebase of the project whose text names datasets that the surveyed text names too."""

    codebase: str
    datasets: int


@dataclass(frozen=True)
class SourceSurvey:
    codebase: str
    folders: tuple[SurveyedFolder, ...]
    datasets: tuple[NamedThing, ...]
    concepts: tuple[NamedThing, ...]
    sharing: tuple[SharingCodebase, ...]
    picture: PartPicture
    without_part: int
    """The count of stored files that no part holds."""


class FoldedTexts:
    """
    The texts of files in the form in which `atlas_find` finds a name by text: lower case, with `_` and `-` read as
    blanks. A name names a file when its form occurs in the text of the file.
    """

    def __init__(self, texts: Mapping[str, str]) -> None:
        self.forms = {path: text.lower().replace("_", " ").replace("-", " ") for path, text in texts.items()}

    def files_naming(self, names: Sequence[str]) -> frozenset[str]:
        """The files that one of the names names. A name of fewer than three characters names nothing, as
        `atlas_find` searches no word that short."""
        named = [form for name in names if len(form := name.lower().replace("_", " ").replace("-", " ").strip()) >= 3]
        return frozenset(path for path, text in self.forms.items() if any(form in text for form in named))

    def counts(self, names: Mapping[str, Sequence[str]]) -> dict[str, int]:
        """By the key of each thing that the texts name, the count of the files that name it."""
        counted = {key: len(self.files_naming(listed)) for key, listed in names.items()}
        return {key: count for key, count in counted.items() if count}


def survey_of(
    picture: PartPicture,
    texts: Mapping[str, str],
    summaries: Mapping[str, str],
    datasets: Mapping[str, Sequence[str]],
    concepts: Mapping[str, Sequence[str]],
    others: Mapping[str, Mapping[str, str]],
) -> SourceSurvey:
    """
    The survey of one codebase. `texts`: the stored text of each file, by its path below the root. `summaries`: the
    stored summary of a file, by its path. `datasets` and `concepts`: by key, the names of each held dataset that a
    claim from another source declares and of each held concept. `others`: by the key of each other codebase of the
    project, the stored text of each of its files.
    """
    folders: defaultdict[str, list[SurveyedFile]] = defaultdict(list)
    for path, text in sorted(texts.items()):
        folders[str(PurePosixPath(path).parent)].append(
            SurveyedFile(path, len(numbered_lines(text)), summaries.get(path))
        )
    folded = FoldedTexts(texts)

    def by_count(counts: Mapping[str, int]) -> tuple[NamedThing, ...]:
        return tuple(
            NamedThing(key, count) for key, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        )

    named_datasets = folded.counts(datasets)
    shared = {
        codebase: len(FoldedTexts(files).counts({key: datasets[key] for key in named_datasets}))
        for codebase, files in others.items()
    }
    return SourceSurvey(
        codebase=picture.codebase,
        folders=tuple(SurveyedFolder(folder, tuple(files)) for folder, files in sorted(folders.items())),
        datasets=by_count(named_datasets),
        concepts=by_count(folded.counts(concepts)),
        sharing=tuple(
            SharingCodebase(codebase, count)
            for codebase, count in sorted(shared.items(), key=lambda item: (-item[1], item[0]))
            if count
        ),
        picture=picture,
        without_part=sum(picture.part_of(path) is None for path in texts),
    )
