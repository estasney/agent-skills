from pathlib import Path

import pytest

from .tools import build_settings, run_export
from .writes import create_loose_entity


@pytest.mark.parametrize("name", ["atlas.sqlite3", "absent/atlas.sqlite3"])
def test_the_export_of_a_missing_path_makes_nothing(tmp_path: Path, name: str) -> None:
    """
    Arrange: the path of a database that is not there, in a folder that is there or not.
    Act: run the export command.
    Assert: it fails and names the path. It writes no RDF, no file and no folder.
    """
    database = tmp_path / name

    done = run_export(database, {})

    assert done.returncode
    assert done.stdout == b""
    assert f"There is no file at {database}." in done.stderr.decode()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("variables", [{"PYTHONIOENCODING": "cp1252"}])
@pytest.mark.parametrize(("name", "label", "description"), [("atlas.sqlite3", "\u5143\u5e33", "table of postings")])
def test_the_export_is_utf_8_in_every_output_encoding(
    tmp_path: Path, variables: dict[str, str], name: str, label: str, description: str
) -> None:
    """
    Arrange: an entity whose label the encoding of the output cannot hold.
    Act: run the export command.
    Assert: it ends without an error, and the label is in the UTF-8 text.
    """
    create_loose_entity(build_settings(tmp_path / name).get_engine(), label, description)

    done = run_export(tmp_path / name, variables)

    assert (done.returncode, done.stderr) == (0, b"")
    assert label in done.stdout.decode("utf-8")
