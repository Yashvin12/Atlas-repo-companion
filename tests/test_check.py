"""Tests for `atlas check` 4-gate validator and `atlas/check` Action wrapper."""

from __future__ import annotations

import errno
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


def test_check_fails_cleanly_on_corrupt_or_invalid_graph_json(
    tmp_path: Path, capsys
) -> None:
    repo = _make_clean_repo(tmp_path)
    graph_path = repo / ".atlas" / "graph.json"

    for payload in (
        b"{not valid json",
        b"\xff\xfe\xfd",
        b"[]",
        b'{"files": "not-a-list", "symbols": []}',
        b'{"files": [{}], "symbols": []}',
    ):
        graph_path.write_bytes(payload)
        code = main(["check", str(repo)])
        captured = capsys.readouterr()
        assert code == 1
        assert "atlas check:" in captured.err
        assert "Traceback" not in captured.err


def test_check_fails_cleanly_on_non_utf8_skill_file(
    tmp_path: Path, capsys
) -> None:
    repo = _make_clean_repo(tmp_path)
    skill = repo / "skills" / "greet-skill" / "SKILL.md"
    skill.write_bytes(b"\xff\xfe\x00Trigger: invalid\n")

    code = main(["check", str(repo)])
    captured = capsys.readouterr()

    assert code == 1
    assert "atlas check:" in captured.err
    assert "broken trigger" in captured.err.lower()
    assert "Traceback" not in captured.err


def test_check_fails_on_missing_or_tampered_shard(
    tmp_path: Path, capsys
) -> None:
    repo = tmp_path / "sharded_repo"
    repo.mkdir()
    lines = []
    for index in range(1, 2050):
        lines.append(f"def f{index:04d}() -> int:")
        lines.append("    return 1")
    (repo / "many.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert run_build(str(repo)) == 0
    capsys.readouterr()

    shard_files = sorted((repo / ".atlas" / "shards").glob("*.json"))
    assert shard_files, "expected build to emit at least one shard"
    target_shard = shard_files[0]
    original_bytes = target_shard.read_bytes()

    # Clean sharded repo passes.
    assert main(["check", str(repo)]) == 0
    capsys.readouterr()

    # Tampered shard JSON (valid JSON, wrong record) fails with drift.
    tampered = json.loads(original_bytes.decode("utf-8"))
    tampered["records"] = []
    target_shard.write_text(
        json.dumps(tampered, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code == 1
    assert "drift" in captured.err.lower()
    assert "Graph Shard" in captured.err
    assert "Traceback" not in captured.err

    # Corrupt / non-UTF-8 shard fails cleanly with drift.
    target_shard.write_bytes(b"\xff\xfe{bad")
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code == 1
    assert "drift" in captured.err.lower()
    assert "Graph Shard" in captured.err
    assert "Traceback" not in captured.err

    # Missing shard fails with drift.
    target_shard.unlink()
    code = main(["check", str(repo)])
    captured = capsys.readouterr()
    assert code == 1
    assert "drift" in captured.err.lower()
    assert "Graph Shard" in captured.err
    assert "Traceback" not in captured.err


def test_check_fails_cleanly_on_oserror_without_leaking_absolute_paths(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    repo = _make_clean_repo(tmp_path)
    real_read_text = Path.read_text
    skill_path = (repo / "skills" / "greet-skill" / "SKILL.md").resolve()
    graph_path = (repo / ".atlas" / "graph.json").resolve()
    codemap_path = (repo / "CODEMAP.md").resolve()

    for target, expected_snippet in (
        (graph_path, ".atlas/graph.json"),
        (skill_path, "broken trigger"),
        (codemap_path, "CODEMAP.md"),
    ):
        def fake_read_text(
            self: Path,
            encoding: str | None = None,
            errors: str | None = None,
            blocked: Path = target,
        ) -> str:
            if self.resolve() == blocked:
                raise PermissionError(
                    errno.EACCES, "Permission denied", str(self.resolve())
                )
            return real_read_text(self, encoding=encoding, errors=errors)

        monkeypatch.setattr(Path, "read_text", fake_read_text)
        code = main(["check", str(repo)])
        captured = capsys.readouterr()
        assert code == 1
        assert "Traceback" not in captured.err
        assert str(tmp_path.resolve()) not in captured.err
        assert repr(str(tmp_path.resolve()))[1:-1] not in captured.err
        assert "Permission denied" in captured.err
        assert expected_snippet in captured.err
        monkeypatch.undo()

    sharded = tmp_path / "sharded_oserror_repo"
    sharded.mkdir()
    lines = []
    for index in range(1, 2050):
        lines.append(f"def f{index:04d}() -> int:")
        lines.append("    return 1")
    (sharded / "many.py").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert run_build(str(sharded)) == 0
    capsys.readouterr()

    shard_file = sorted((sharded / ".atlas" / "shards").glob("*.json"))[0].resolve()
    real_read_bytes = Path.read_bytes

    def fake_read_bytes(self: Path) -> bytes:
        if self.resolve() == shard_file:
            raise PermissionError(
                errno.EACCES, "Permission denied", str(self.resolve())
            )
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fake_read_bytes)
    code = main(["check", str(sharded)])
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert str(tmp_path.resolve()) not in captured.err
    assert repr(str(tmp_path.resolve()))[1:-1] not in captured.err
    assert "Permission denied" in captured.err
    assert "Graph Shard" in captured.err
