"""Tests for the frozen Eval Suite dataset, schema, and freeze record."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVAL_DIR = ROOT / "eval"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")


def _run_freeze_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "eval.freeze", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def test_pinned_repos_have_valid_shas_and_mkdocs_material_fallback() -> None:
    repos_path = EVAL_DIR / "repos.json"
    data = json.loads(repos_path.read_text(encoding="utf-8"))

    assert data["schema_version"] == 1
    repos = data["repos"]
    assert set(repos) == {"typer", "zod", "hono"}

    expected_shas = {
        "typer": "ee53314c1a832640a440b857f74d3f886ca521d5",
        "zod": "9758cb66f47e82328f80ca59974dad0707f9ed48",
        "hono": "717dc17cb80bff270ddc557614fe3c3e1b916a1f",
    }
    for name, expected_sha in expected_shas.items():
        entry = repos[name]
        assert HEX40.match(entry["sha"]), f"Invalid SHA for {name}: {entry['sha']}"
        assert entry["sha"] == expected_sha
        assert entry["atlas_check"]["exit_code"] == 0
        assert entry["atlas_build"]["graph_hash"].startswith("sha256:")

    fallback = data["fallback"]
    assert fallback["from"] == "mkdocs-material"
    assert fallback["to"] == "hono"
    assert "0006" in fallback["adr"]
    assert "CODEMAP.md" in fallback["rejection_metrics"]["error"]
    assert fallback["rejection_metrics"]["sha"] == "bcc3f28764178139b4cee96b9fb0c2ccd9bf2bd2"
    assert fallback["rejection_metrics"]["total_files"] == 15241
    assert fallback["rejection_metrics"]["svg_files"] == 14347
    assert fallback["rejection_metrics"]["atlas_build_exit_code"] == 1
    assert repos["hono"]["fallback_for"] == "mkdocs-material"
    assert "click" in repos["hono"]["fallback_reason"].lower()


def test_tasks_dataset_has_30_valid_tasks_covering_all_repos_and_categories() -> None:
    repos_data = json.loads((EVAL_DIR / "repos.json").read_text(encoding="utf-8"))["repos"]
    tasks_data = json.loads((EVAL_DIR / "tasks.json").read_text(encoding="utf-8"))

    assert tasks_data["schema_version"] == 1
    tasks = tasks_data["tasks"]
    assert len(tasks) == 30

    task_ids = [t["id"] for t in tasks]
    assert len(set(task_ids)) == 30

    per_repo_counts = {repo: 0 for repo in repos_data}
    categories_seen: set[str] = set()
    categories_per_repo: dict[str, set[str]] = {repo: set() for repo in repos_data}

    for task in tasks:
        repo = task["repo"]
        assert repo in repos_data
        per_repo_counts[repo] += 1

        assert HEX40.match(task["repo_sha"])
        assert task["repo_sha"] == repos_data[repo]["sha"]

        category = task["category"]
        assert category in {"symbol", "call_chain", "signature"}
        categories_seen.add(category)
        categories_per_repo[repo].add(category)

        assert isinstance(task["question"], str) and task["question"].strip()

        start_entry = task["start_entry"]
        assert set(start_entry) >= {"id", "name", "kind", "target", "path", "line"}
        assert start_entry["id"].startswith("entry:")
        assert start_entry["target"].startswith("symbol:")
        assert isinstance(start_entry["line"], int) and start_entry["line"] > 0

        evidence = task["expected_evidence"]
        assert evidence["kind"] == category
        assert isinstance(evidence["symbols"], list) and len(evidence["symbols"]) >= 1
        assert all(s.startswith("symbol:") for s in evidence["symbols"])
        assert isinstance(evidence["file_paths"], list) and len(evidence["file_paths"]) >= 1

        if category == "call_chain":
            chain = evidence["call_chain"]
            assert isinstance(chain, list) and len(chain) >= 2
            assert all(s.startswith("symbol:") for s in chain)
        elif category == "signature":
            sigs = evidence["signatures"]
            assert isinstance(sigs, dict) and len(sigs) >= 1
            for sym_id, sig in sigs.items():
                assert sym_id in evidence["symbols"]
                assert isinstance(sig, str) and sig.strip()

    assert per_repo_counts == {"typer": 10, "zod": 10, "hono": 10}
    assert categories_seen == {"symbol", "call_chain", "signature"}
    for repo, cats in categories_per_repo.items():
        assert cats == {"symbol", "call_chain", "signature"}, f"{repo} missing categories: {cats}"


def test_prompts_and_rubric_fix_model_modes_scoring_and_metrics() -> None:
    prompts = json.loads((EVAL_DIR / "prompts.json").read_text(encoding="utf-8"))
    assert prompts["schema_version"] == 1
    assert prompts["fixed_model_version"] == "claude-sonnet-4-20250514"
    assert prompts["max_steps"] == 15
    assert prompts["temperature"] == 0

    required_output_keys = {"symbols", "call_chain", "signatures", "files", "explanation"}
    assert set(prompts["output_schema"]["required"]) == required_output_keys

    modes = prompts["modes"]
    assert set(modes) == {"atlas", "grep_only"}
    for mode_name, mode_cfg in modes.items():
        combined = f"{mode_cfg['system_prompt']}\n{mode_cfg['user_prompt_template']}"
        for key in required_output_keys:
            assert key in combined, f"{mode_name} prompt missing output key {key}"
        assert "{question}" in mode_cfg["user_prompt_template"]
        assert "{repo}" in mode_cfg["user_prompt_template"]

    assert ".atlas/" in modes["grep_only"]["forbidden_paths"]
    assert "CODEMAP.md" in modes["grep_only"]["forbidden_paths"]
    assert ".atlas/" in modes["atlas"]["forbidden_paths"]

    rubric = json.loads((EVAL_DIR / "rubric.json").read_text(encoding="utf-8"))
    assert rubric["schema_version"] == 1
    assert rubric["pass_threshold"] == 1.0
    assert set(rubric["categories"]) == {"symbol", "call_chain", "signature"}
    for category, rule in rubric["categories"].items():
        assert pytest.approx(1.0) == sum(rule["weights"].values()), category
    expected_metrics = [
        "accuracy",
        "passed",
        "steps",
        "input_tokens",
        "output_tokens",
        "total_tokens",
    ]
    assert rubric["required_scoreboard_metrics"] == expected_metrics


def test_committed_freeze_record_verifies_cleanly_and_lf_normalizes(
    tmp_path: Path,
) -> None:
    from eval.freeze import verify_freeze

    record = json.loads((EVAL_DIR / "FREEZE.json").read_text(encoding="utf-8"))
    assert record["schema_version"] == 1
    assert HEX_COMMIT.match(record["base_commit"])
    assert record["status"] == "frozen"
    assert record["unfreeze_reason"] is None
    assert record["reviewed_by"] is None

    expected_keys = {
        "eval/prompts.json",
        "eval/repos.json",
        "eval/rubric.json",
        "eval/tasks.json",
    }
    assert set(record["files"]) == expected_keys
    for rel_path, recorded_digest in record["files"].items():
        raw = (ROOT / rel_path).read_bytes().replace(b"\r\n", b"\n")
        expected_digest = f"sha256:{hashlib.sha256(raw).hexdigest()}"
        assert recorded_digest == expected_digest

    result = verify_freeze(EVAL_DIR)
    assert result.ok is True
    assert result.status == "frozen"
    assert result.freeze_hash == record["freeze_hash"]
    assert result.errors == ()
    assert result.drifted_files == ()

    # CRLF line endings in a copied file must hash identically to LF.
    copied_eval = tmp_path / "eval"
    shutil.copytree(EVAL_DIR, copied_eval)
    tasks_bytes = (copied_eval / "tasks.json").read_bytes().replace(b"\r\n", b"\n")
    (copied_eval / "tasks.json").write_bytes(tasks_bytes.replace(b"\n", b"\r\n"))
    assert verify_freeze(copied_eval).ok is True

    # CLI --verify exits 0 on committed suite.
    proc = _run_freeze_cli("--verify")
    assert proc.returncode == 0, proc.stderr
    assert "frozen" in proc.stdout.lower()


@pytest.mark.parametrize(
    "filename",
    ["tasks.json", "rubric.json", "prompts.json", "repos.json"],
)
def test_freeze_verification_fails_when_frozen_file_edited_without_unfreeze(
    tmp_path: Path, filename: str
) -> None:
    from eval.freeze import verify_freeze

    copied_eval = tmp_path / "eval"
    shutil.copytree(EVAL_DIR, copied_eval)

    target = copied_eval / filename
    data = json.loads(target.read_text(encoding="utf-8"))
    data["_tamper"] = "unreviewed-edit"
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    result = verify_freeze(copied_eval)
    assert result.ok is False
    assert result.status == "invalid"
    assert f"eval/{filename}" in result.drifted_files
    assert any(filename in err for err in result.errors)

    proc = _run_freeze_cli("--verify", "--eval-dir", str(copied_eval))
    assert proc.returncode == 1


def test_reviewed_unfreeze_recognized_and_unreviewed_unfreeze_fails(
    tmp_path: Path,
) -> None:
    from eval.freeze import verify_freeze

    copied_eval = tmp_path / "eval"
    shutil.copytree(EVAL_DIR, copied_eval)

    # Unreviewed unfreeze or stale reviewer on frozen record must fail.
    for bad_patch in (
        {"status": "unfrozen", "unfreeze_reason": None, "reviewed_by": None},
        {"status": "unfrozen", "unfreeze_reason": "  ", "reviewed_by": "alice"},
        {"status": "unfrozen", "unfreeze_reason": "fix typo", "reviewed_by": ""},
        {"status": "frozen", "reviewed_by": "stray-reviewer"},
    ):
        freeze_path = copied_eval / "FREEZE.json"
        record = json.loads((EVAL_DIR / "FREEZE.json").read_text(encoding="utf-8"))
        record.update(bad_patch)
        freeze_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")

        result = verify_freeze(copied_eval)
        assert result.ok is False
        assert result.status == "invalid"

    # Explicit reviewed unfreeze via CLI --write is recognized even when a file is edited.
    tasks_path = copied_eval / "tasks.json"
    tasks_data = json.loads(tasks_path.read_text(encoding="utf-8"))
    tasks_data["tasks"][0]["question"] += " (reviewed edit)"
    tasks_path.write_text(json.dumps(tasks_data, indent=2) + "\n", encoding="utf-8")

    write_proc = _run_freeze_cli(
        "--write",
        "--eval-dir",
        str(copied_eval),
        "--status",
        "unfrozen",
        "--reason",
        "Reviewed task wording clarification in issue #99",
        "--reviewed-by",
        "maintainer-handle",
    )
    assert write_proc.returncode == 0, write_proc.stderr

    reviewed_result = verify_freeze(copied_eval)
    assert reviewed_result.ok is True
    assert reviewed_result.status == "unfrozen"
    assert reviewed_result.unfreeze_reason == "Reviewed task wording clarification in issue #99"
    assert reviewed_result.reviewed_by == "maintainer-handle"

    # Strict require_frozen rejects even a reviewed unfreeze.
    strict_result = verify_freeze(copied_eval, require_frozen=True)
    assert strict_result.ok is False
    assert strict_result.status == "unfrozen"
