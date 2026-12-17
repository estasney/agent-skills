import os
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from data_atlas.inventory import Reason, Tag, listing, load, survey, tag

NAMES = ["a", "b", "log", "x.py", "y.log", "build", "Build", "deep", "a b", "#c", "!d", ".hid"]
PATTERNS = [
    "*.log",
    "build/",
    "/build",
    "build",
    "**/deep",
    "deep/**",
    "a/**/b",
    "!*.log",
    "!build/",
    "*",
    "!x.py",
    "?.py",
    "[ab]*",
    "\\#c",
    "\\!d",
    "/*.py",
    "deep/*.py",
    "**/*.py",
    "*/",
    "!/a",
    "b/",
    "a/b",
]


def git(repo: Path, *args: str) -> set[str]:
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True).stdout
    return set(out.decode().split("\0")) - {""}


def git_view(repo: Path) -> set[str]:
    return git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")


def init(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def grow(root: Path, rng: random.Random, depth: int = 0) -> None:
    for name in rng.sample(NAMES, rng.randint(1, 4)):
        match depth < 3 and rng.random() < 0.4:
            case True:
                (root / name).mkdir()
                grow(root / name, rng, depth + 1)
            case False:
                (root / name).write_text("x")
    if rng.random() < 0.6:
        (root / ".gitignore").write_text("\n".join(rng.sample(PATTERNS, rng.randint(1, 5))) + "\n")


@pytest.mark.parametrize("seed", range(1000))
def test_listing_matches_git_for_any_gitignore_tree(tmp_path: Path, seed: int) -> None:
    repo = init(tmp_path / "repo")
    grow(repo, random.Random(seed))
    assert set(listing(repo)) == git_view(repo)


def test_tracked_file_matching_gitignore_is_listed(tmp_path: Path) -> None:
    repo = init(tmp_path / "repo")
    (repo / "keep.cfg").write_text("x")
    subprocess.run(["git", "-C", str(repo), "add", "keep.cfg"], check=True)
    (repo / ".gitignore").write_text("*.cfg\n")
    assert set(listing(repo)) == git_view(repo)


def test_gitignore_with_byte_order_mark(tmp_path: Path) -> None:
    repo = init(tmp_path / "repo")
    (repo / ".gitignore").write_bytes(b"\xef\xbb\xbf*.log\n")
    (repo / "a.log").write_text("x")
    assert set(listing(repo)) == git_view(repo)


def test_gitignore_not_utf8_does_not_stop_the_listing(tmp_path: Path) -> None:
    repo = init(tmp_path / "repo")
    (repo / ".gitignore").write_bytes(b"# caf\xe9\n*.log\n")
    (repo / "a.log").write_text("x")
    (repo / "b.py").write_text("x")
    assert set(listing(repo)) == git_view(repo)


def test_symlink_to_folder_is_an_entry(tmp_path: Path) -> None:
    repo = init(tmp_path / "repo")
    (repo / "real").mkdir()
    (repo / "real" / "f.py").write_text("x")
    os.symlink("real", repo / "linkdir")
    assert set(listing(repo)) == git_view(repo)


def test_git_file_is_not_an_entry(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: /elsewhere\n")
    (repo / "a.py").write_text("x")
    assert listing(repo) == ["a.py"]


def test_one_unencodable_file_name_does_not_lose_the_others(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("x")
    (repo / os.fsdecode(b"bad\xff.py")).write_text("x")
    rows = survey(tmp_path / "ws", repo)
    assert "a.py" in [row.entry for row in rows]
    assert len(load(tmp_path / "ws", repo).rows) == 2


@pytest.mark.parametrize("first", list(Reason))
def test_listed_entry_is_never_reported_extra(tmp_path: Path, first: Reason) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("x")
    survey(tmp_path / "ws", repo)
    tag(tmp_path / "ws", repo, [Tag(entry="a.py", reason=first)])
    checked = tag(tmp_path / "ws", repo, [Tag(entry="a.py", reason=Reason.UNKNOWN)])
    assert "a.py" not in checked.extra


def test_cloned_repository_matches_git(tmp_path: Path) -> None:
    repo = tmp_path / "flask"
    cloned = subprocess.run(
        ["git", "clone", "-q", "--depth", "1", "https://github.com/pallets/flask.git", str(repo)],
        check=False,
        capture_output=True,
    )
    if cloned.returncode:
        pytest.skip("clone failed")
    assert set(listing(repo)) == git_view(repo)
    shutil.rmtree(repo)
