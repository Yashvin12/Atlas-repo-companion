"""Black-box and unit tests for `atlas slim` relocation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support import run_atlas

FIXED_HEADINGS = ("## Map", "## Commands", "## Query first, then read")


def _detail_section(name: str, count: int, slug: str) -> tuple[str, list[str]]:
    facts = [
        f"{slug} fact {index:02d}: preserve this unique detail line {index:02d}."
        for index in range(1, count + 1)
    ]
    return f"## {name}\n\n" + "\n".join(f"- {fact}" for fact in facts), facts


def _oversize_agents() -> tuple[str, list[str]]:
    sections: list[str] = []
    facts: list[str] = []
    for name, count, slug in (
        ("Architecture", 18, "architecture"),
        ("Testing", 14, "testing"),
        ("Release process", 12, "release"),
    ):
        section, section_facts = _detail_section(name, count, slug)
        sections.append(section)
        facts.extend(section_facts)

    text = "\n\n".join(
        [
            "# Atlas Fixture Instructions",
            "## Map",
            "- `CODEMAP.md` is the map.",
            "## Commands",
            "- `atlas build` then `atlas check`.",
            "## Query first, then read",
            "1. Query the graph before opening files.",
            *sections,
        ]
    )
    return text + "\n", facts


def _write_repo(tmp_path: Path, agents: str | None = None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hello {name}'\n",
        encoding="utf-8",
    )
    (repo / "AGENTS.md").write_text(
        agents if agents is not None else _oversize_agents()[0],
        encoding="utf-8",
    )
    return repo


def _all_instruction_text(repo: Path) -> str:
    parts = [(repo / "AGENTS.md").read_text(encoding="utf-8")]
    parts.extend(
        path.read_text(encoding="utf-8")
        for path in sorted(repo.glob("skills/*/SKILL.md"))
    )
    return "\n".join(parts)


def _count(text: str, needle: str) -> int:
    return text.count(needle)


def test_slim_no_llm_relocates_detail_within_budget_and_check_passes(
    tmp_path: Path,
) -> None:
    repo = _write_repo(tmp_path)
    assert run_atlas("build", cwd=repo).returncode == 0

    result = run_atlas("slim", "--no-llm", cwd=repo)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""

    agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert len(agents.splitlines()) <= 60
    assert len(agents.encode("utf-8")) // 4 <= 1500
    for heading in FIXED_HEADINGS:
        assert heading in agents
    assert "CODEMAP.md" in agents
    assert "atlas build" in agents
    assert "atlas serve" in agents
    assert "atlas check" in agents
    assert "list_entries" in agents

    skills = sorted(repo.glob("skills/*/SKILL.md"))
    assert len(skills) == 3
    for skill in skills:
        lines = skill.read_text(encoding="utf-8").splitlines()
        assert lines[0].startswith("Trigger: ")
        assert lines[0][len("Trigger: ") :].strip()
        body = "\n".join(lines[1:])
        assert "Back-pointer: AGENTS.md#" in body

    _text, facts = _oversize_agents()
    combined = _all_instruction_text(repo)
    for fact in facts:
        assert _count(combined, fact) == 1, fact

    check = run_atlas("check", cwd=repo)
    assert check.returncode == 0, check.stderr


def test_slim_is_idempotent_and_never_removes_generated_skills(tmp_path: Path) -> None:
    repo = _write_repo(tmp_path)
    first = run_atlas("slim", "--no-llm", cwd=repo)
    assert first.returncode == 0, first.stderr
    before_agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    before_skills = {
        path.relative_to(repo).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(repo.glob("skills/*/SKILL.md"))
    }
    assert before_skills

    second = run_atlas("slim", "--no-llm", cwd=repo)
    assert second.returncode == 0, second.stderr
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == before_agents
    after_skills = {
        path.relative_to(repo).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(repo.glob("skills/*/SKILL.md"))
    }
    assert after_skills == before_skills


def test_slim_cost_cap_aborts_before_any_write(tmp_path: Path) -> None:
    repo = _write_repo(tmp_path)
    before = (repo / "AGENTS.md").read_text(encoding="utf-8")

    result = run_atlas("slim", "--max-cost", "0", cwd=repo)
    assert result.returncode == 1
    assert result.stdout == ""
    assert "--max-cost" in result.stderr
    assert "aborting before any LLM call" in result.stderr
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == before
    assert not (repo / "skills").exists()


def test_slim_cap_aborts_before_any_llm_call(tmp_path: Path) -> None:
    from atlas.slim import SlimBudgetError, slim_repository

    repo = _write_repo(tmp_path)
    phraser = _RecordingPhraser()
    before = (repo / "AGENTS.md").read_text(encoding="utf-8")

    with pytest.raises(SlimBudgetError):
        slim_repository(repo, phraser=phraser, max_cost_usd=0.0)

    assert phraser.calls == []
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == before
    assert not (repo / "skills").exists()


def test_slim_no_llm_path_ignores_cost_cap_and_needs_no_keys(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _write_repo(tmp_path)
    for key in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    result = run_atlas("slim", "--no-llm", "--max-cost", "0", cwd=repo)
    assert result.returncode == 0, result.stderr
    assert (repo / "AGENTS.md").is_file()
    assert list(repo.glob("skills/*/SKILL.md"))


def test_slim_default_run_is_key_free_and_uses_heuristic(
    tmp_path: Path, monkeypatch
) -> None:
    repo = _write_repo(tmp_path)
    for key in (
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    result = run_atlas("slim", cwd=repo)
    assert result.returncode == 0, result.stderr
    assert "heuristic" in result.stdout
    assert (repo / "AGENTS.md").is_file()
    assert list(repo.glob("skills/*/SKILL.md"))


def test_slim_no_llm_never_calls_a_phraser(tmp_path: Path) -> None:
    from atlas.slim import slim_repository

    repo = _write_repo(tmp_path)
    phraser = _RecordingPhraser()
    report = slim_repository(
        repo,
        no_llm=True,
        phraser=phraser,
        max_cost_usd=0.0,
    )
    assert report.llm_used is False
    assert phraser.calls == []


class _RecordingPhraser:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def phrase_trigger(self, *, heading: str, body: str) -> str:
        self.calls.append((heading, body))
        return f"when {heading.lower()} needs a targeted read"


def test_slim_llm_phrasing_only_changes_triggers_and_never_sees_graph_facts(
    tmp_path: Path,
) -> None:
    from atlas.slim import slim_repository

    repo = _write_repo(tmp_path)
    graph_dir = repo / ".atlas"
    graph_dir.mkdir()
    (graph_dir / "graph.json").write_text(
        json.dumps({"sentinel": "GRAPH_TOPOLOGY_SENTINEL"}),
        encoding="utf-8",
    )

    phraser = _RecordingPhraser()
    report = slim_repository(repo, phraser=phraser, max_cost_usd=10.0)

    assert report.llm_used is True
    assert len(phraser.calls) == len(report.relocated) == 3
    assert all("GRAPH_TOPOLOGY_SENTINEL" not in body for _, body in phraser.calls)

    _text, facts = _oversize_agents()
    combined = _all_instruction_text(repo)
    for fact in facts:
        assert _count(combined, fact) == 1, fact

    for skill in sorted(repo.glob("skills/*/SKILL.md")):
        first_line = skill.read_text(encoding="utf-8").splitlines()[0]
        assert first_line.startswith("Trigger: when ")
        assert first_line.endswith(" needs a targeted read")


def test_slim_llm_failure_falls_back_to_heuristic_without_losing_facts(
    tmp_path: Path,
) -> None:
    from atlas.slim import slim_repository

    class BrokenPhraser:
        def phrase_trigger(self, *, heading: str, body: str) -> str:
            raise RuntimeError("provider unavailable")

    repo = _write_repo(tmp_path)
    report = slim_repository(repo, phraser=BrokenPhraser(), max_cost_usd=10.0)
    assert report.llm_used is True
    assert report.warnings and "provider unavailable" in report.warnings[0]

    combined = _all_instruction_text(repo)
    for fact in _oversize_agents()[1]:
        assert _count(combined, fact) == 1, fact


def test_slim_adds_fixed_sections_when_input_omits_them(tmp_path: Path) -> None:
    repo = _write_repo(
        tmp_path,
        "# Tiny Instructions\n\n## Architecture\n\nOne unique architecture fact.\n",
    )
    result = run_atlas("slim", "--no-llm", cwd=repo)
    assert result.returncode == 0, result.stderr

    agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    for heading in FIXED_HEADINGS:
        assert heading in agents
    assert "One unique architecture fact." in "\n".join(
        path.read_text(encoding="utf-8")
        for path in repo.glob("skills/*/SKILL.md")
    )


def test_slim_handles_h1_fixed_sections_without_mistaking_map_for_title(
    tmp_path: Path,
) -> None:
    repo = _write_repo(
        tmp_path,
        "\n".join(
            [
                "# Map",
                "- `CODEMAP.md` exists.",
                "# Commands",
                "- `atlas build` and `atlas check`.",
                "# Query first, then read",
                "1. Query the graph.",
                "# Architecture",
                "- One unique architecture fact.",
                "",
            ]
        ),
    )
    result = run_atlas("slim", "--no-llm", cwd=repo)
    assert result.returncode == 0, result.stderr

    agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    for heading in FIXED_HEADINGS:
        assert heading in agents
    skills = list(repo.glob("skills/*/SKILL.md"))
    assert len(skills) == 1
    assert skills[0].parent.name == "architecture"
    assert "One unique architecture fact." in skills[0].read_text(encoding="utf-8")


def test_slim_relocates_oversize_fixed_sections_too(tmp_path: Path) -> None:
    from atlas.slim import slim_repository

    command_facts = [
        f"command fact {index:02d}: preserve this command detail." for index in range(1, 90)
    ]
    agents = "\n".join(
        [
            "# Commands Fixture",
            "## Map",
            "- `CODEMAP.md` exists.",
            "## Commands",
            *[f"- {fact}" for fact in command_facts],
            "## Query first, then read",
            "1. Query first.",
            "## Architecture",
            "- One architecture fact.",
            "",
        ]
    )
    repo = _write_repo(tmp_path, agents)
    report = slim_repository(repo, no_llm=True)

    agents_text = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert len(agents_text.splitlines()) <= 60
    assert report.kept == ()
    assert "commands" in report.relocated
    combined = _all_instruction_text(repo)
    for fact in command_facts:
        assert _count(combined, fact) == 1, fact


def test_slim_preserves_existing_user_skill_and_uses_collision_suffix(
    tmp_path: Path,
) -> None:
    repo = _write_repo(
        tmp_path,
        "# Tiny Instructions\n\n## Architecture\n\nOne unique architecture fact.\n",
    )
    user_skill = repo / "skills" / "architecture" / "SKILL.md"
    user_skill.parent.mkdir(parents=True)
    user_skill.write_text("# User-authored skill\n\nDo not replace me.\n", encoding="utf-8")

    result = run_atlas("slim", "--no-llm", cwd=repo)
    assert result.returncode == 0, result.stderr
    assert user_skill.read_text(encoding="utf-8") == (
        "# User-authored skill\n\nDo not replace me.\n"
    )
    generated = repo / "skills" / "architecture-2" / "SKILL.md"
    assert generated.is_file()
    assert generated.read_text(encoding="utf-8").startswith("Trigger: ")


def test_slim_supports_custom_input_path_and_back_pointer(tmp_path: Path) -> None:
    repo = _write_repo(tmp_path)
    custom = repo / "docs" / "INSTRUCTIONS.md"
    custom.parent.mkdir()
    custom.write_text(_oversize_agents()[0], encoding="utf-8")

    result = run_atlas(
        "slim", "--no-llm", "--input", "docs/INSTRUCTIONS.md", cwd=repo
    )
    assert result.returncode == 0, result.stderr
    assert len(custom.read_text(encoding="utf-8").splitlines()) <= 60
    for skill in repo.glob("skills/*/SKILL.md"):
        assert "Back-pointer: docs/INSTRUCTIONS.md#" in skill.read_text(encoding="utf-8")


def test_slim_missing_or_empty_input_fails_cleanly(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    missing = run_atlas("slim", "--no-llm", cwd=repo)
    assert missing.returncode == 1
    assert "input file not found" in missing.stderr
    assert "Traceback" not in missing.stderr

    (repo / "AGENTS.md").write_text("", encoding="utf-8")
    empty = run_atlas("slim", "--no-llm", cwd=repo)
    assert empty.returncode == 1
    assert "empty" in empty.stderr
    assert "Traceback" not in empty.stderr


def test_slim_help_documents_budget_and_input_options(atlas) -> None:
    result = atlas("slim", "--help")
    assert result.returncode == 0
    assert result.stderr == ""
    for option in ("--input", "--no-llm", "--max-cost", "path"):
        assert option in result.stdout
