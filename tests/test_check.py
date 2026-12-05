"""Tests for `atlas check` 4-gate validator and `atlas/check` Action wrapper."""

from __future__ import annotations

import json
import re
from pathlib import Path

from atlas.build import run_build
from atlas.cli import main


def _make_clean_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n    return f'hello {name}'\n",
        encoding="utf-8",
    )
    skill_dir = repo / "skills" / "greet-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "Trigger: when greeting users\n\n# Greet Skill\n\nUse `greet()`.\n",
        encoding="utf-8",
    )
    assert run_build(str(repo)) == 0
    return repo


def test_check_clean_repo_passes(tmp_path: Path, capsys) -> None:
    repo = _make_clean_repo(tmp_path)
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code == 0
    assert "ok" in captured.out.lower() or "pass" in captured.out.lower()


def test_check_fails_on_broken_path(tmp_path: Path, capsys) -> None:
    repo = _make_clean_repo(tmp_path)
    (repo / "app.py").unlink()
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code != 0
    assert "broken path" in captured.err.lower()


def test_check_fails_on_stale_signature(tmp_path: Path, capsys) -> None:
    repo = _make_clean_repo(tmp_path)
    (repo / "app.py").write_text(
        "def greet(name: str, excited: bool = False) -> str:\n"
        "    return f'hello {name}'\n",
        encoding="utf-8",
    )
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code != 0
    assert "stale signature" in captured.err.lower()


def test_check_fails_on_missing_or_malformed_trigger(tmp_path: Path, capsys) -> None:
    repo = _make_clean_repo(tmp_path)
    skill = repo / "skills" / "greet-skill" / "SKILL.md"

    # Missing Trigger header
    skill.write_text("# Greet Skill\n\nNo trigger here.\n", encoding="utf-8")
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code != 0
    assert "broken trigger" in captured.err.lower()

    # Empty Trigger value
    skill.write_text("Trigger:   \n\n# Greet Skill\n\nBody.\n", encoding="utf-8")
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code != 0
    assert "broken trigger" in captured.err.lower()

    # Trigger with no skill body
    skill.write_text("Trigger: when greeting\n", encoding="utf-8")
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code != 0
    assert "broken trigger" in captured.err.lower()


def test_check_fails_on_drift(tmp_path: Path, capsys) -> None:
    repo = _make_clean_repo(tmp_path)
    codemap = repo / "CODEMAP.md"
    text = codemap.read_text(encoding="utf-8")
    # Corrupt the graph_hash in CODEMAP.md without touching source files
    corrupted = re.sub(
        r"graph_hash:\s*`?[0-9a-f]+`?",
        "graph_hash: `0000000000000000`",
        text,
        count=1,
    )
    if corrupted == text:
        # Fallback: append a drift comment if hash format differs
        corrupted = text + "\n<!-- drifted -->\n"
    codemap.write_text(corrupted, encoding="utf-8")

    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code != 0
    assert "drift" in captured.err.lower()


def test_check_warnings_do_not_fail(tmp_path: Path, capsys) -> None:
    repo = _make_clean_repo(tmp_path)
    # Add an extra unreferenced file (opaque or new) — wait: adding a file
    # changes the graph hash (drift). Instead, test a repo with no skills/ dir
    # which emits a warning on stderr but still passes.
    (repo / "skills" / "greet-skill" / "SKILL.md").unlink()
    (repo / "skills" / "greet-skill").rmdir()
    (repo / "skills").rmdir()
    assert run_build(str(repo)) == 0
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code == 0
    assert "warning" in captured.err.lower()


def test_action_wrapper_is_pinned_and_forwards_to_atlas_check() -> None:
    action_file = Path(__file__).resolve().parent.parent / "atlas" / "check" / "action.yml"
    assert action_file.exists(), "atlas/check/action.yml must exist"
    content = action_file.read_text(encoding="utf-8")

    pin = re.search(
        r'atlas-sha:\s*\n(?:.*\n)*?\s*default:\s*"([0-9a-f]{40})"',
        content,
    )
    assert pin, "Action must pin atlas by a 40-character SHA"
    assert not re.search(r"@(?:main|master|latest)\b", content)
    assert re.search(
        r'atlas check "\$\{\{ inputs\.path \}\}"',
        content,
    ), "Action must forward the path to atlas check"
