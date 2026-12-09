from pathlib import Path


def which_system(agent: str) -> list[str]:
    """The numbered steps of the Which system section of an agent template."""
    text = (Path(__file__).parent.parent / "catalog" / "agents" / f"{agent}.md.j2").read_text(encoding="utf-8")
    section = text.split("## Which system", 1)[1].split("\n## ", 1)[0]
    return [line for line in section.splitlines() if line[:1].isdigit()]


def test_the_verifier_takes_the_system_of_a_statement_as_the_extractor_does() -> None:
    """
    Arrange: the extractor and the verifier templates.
    Act: read the steps of their Which system sections.
    Assert: the verifier has the extractor's steps, and its rule to reject keeps the extractor's exception for a
    unit that shows another system than the system of the repo.
    """
    extractor, verifier = which_system("atlas-extractor"), which_system("atlas-verifier")
    rejecting = [step for step in verifier if "Reject" in step]

    assert verifier[: len(extractor)] == extractor
    assert len(rejecting) == 1
    assert "unless the unit shows another system" in rejecting[0]


def test_the_verifier_rejects_a_person_named_by_a_heading() -> None:
    """
    Arrange: the verifier template.
    Act: read its text.
    Assert: it rejects a person claim whose name is a heading and not the name of a person.
    """
    text = (Path(__file__).parent.parent / "catalog" / "agents" / "atlas-verifier.md.j2").read_text(encoding="utf-8")

    assert "Reject a person claim whose name is a heading" in text


def test_the_worker_templates_say_that_a_refusal_of_the_arguments_uses_no_attempt() -> None:
    """
    Arrange: the extractor and the verifier templates.
    Act: read their text.
    Assert: neither says that each refusal uses an attempt, and each says that a refusal of the arguments uses none.
    """
    agents = Path(__file__).parent.parent / "catalog" / "agents"
    texts = [(agents / f"{agent}.md.j2").read_text(encoding="utf-8") for agent in ("atlas-extractor", "atlas-verifier")]

    assert all("Each refusal uses one attempt" not in text for text in texts)
    assert all("A refusal of the arguments, before a finding" in text for text in texts)


def test_the_matcher_records_its_judgments_with_its_one_writing_tool() -> None:
    """
    Arrange: the matcher template.
    Act: read its tools and its text.
    Assert: it takes atlas_concept and atlas_submit_matches, and records only with atlas_submit_matches.
    """
    text = (Path(__file__).parent.parent / "catalog" / "agents" / "atlas-matcher.md.j2").read_text(encoding="utf-8")
    tools = next(line for line in text.splitlines() if line.startswith("tools: "))

    assert tools == "tools: {{ tool_prefix }}atlas_concept, {{ tool_prefix }}atlas_submit_matches"
    assert "Record only with atlas_submit_matches." in text
    assert "Never record anything." not in text
