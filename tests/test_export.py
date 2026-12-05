"""Black-box and unit tests for `atlas export` bundles and the Viewer."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from tests.support import copy_fixture, run_atlas

BUNDLE = "atlas-bundle"
TIMESTAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")


def _prepared_repo(tmp_path: Path) -> Path:
    repo = copy_fixture(tmp_path, "python_repo")
    (repo / "AGENTS.md").write_text(
        "\n".join(
            [
                "# Export Fixture Instructions",
                "",
                "## Map",
                "- `CODEMAP.md` is the map.",
                "",
                "## Commands",
                "- `atlas build` then `atlas check`.",
                "",
                "## Query first, then read",
                "1. Query the graph before opening files.",
                "",
                "## Architecture",
                "",
                "The export bundle must remain deterministic and offline.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    assert run_atlas("build", cwd=repo).returncode == 0
    slim = run_atlas("slim", "--no-llm", cwd=repo)
    assert slim.returncode == 0, slim.stderr
    return repo


def _graph(repo: Path) -> dict:
    return json.loads(
        (repo / ".atlas" / "graph.json").read_text(encoding="utf-8")
    )


def _bundle_files(bundle: Path) -> dict[str, bytes]:
    return {
        path.relative_to(bundle).as_posix(): path.read_bytes()
        for path in sorted(bundle.rglob("*"))
        if path.is_file()
    }


def _digest(payload: bytes) -> str:
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def test_export_writes_manifest_inventory_and_payloads(tmp_path: Path) -> None:
    repo = _prepared_repo(tmp_path)

    result = run_atlas("export", cwd=repo)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert result.stdout.startswith("atlas export: wrote ")
    assert "atlas-bundle/" in result.stdout

    bundle = repo / BUNDLE
    assert bundle.is_dir()
    assert (bundle / "AGENTS.md").is_file()
    assert (bundle / "CODEMAP.md").is_file()
    assert (bundle / "llms.txt").is_file()
    assert (bundle / "viewer" / "index.html").is_file()
    assert list((bundle / "viewer").iterdir()) == [bundle / "viewer" / "index.html"]
    assert list((bundle / "skills").rglob("SKILL.md"))

    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    graph = _graph(repo)
    assert manifest["schema_version"] == 1
    assert manifest["bundle_version"] == "1.0.0"
    assert manifest["atlas_version"] == graph["atlas_version"] == "0.1.0"
    assert manifest["source_sha"] == graph["source_sha"]
    assert manifest["graph_hash"] == graph["graph_hash"]
    assert manifest["file_count"] == len(manifest["files"])
    assert "manifest.json" not in manifest["files"]

    files = _bundle_files(bundle)
    assert set(manifest["files"]) == set(files) - {"manifest.json"}
    for relative, digest in manifest["files"].items():
        assert digest == _digest(files[relative]), relative

    assert (bundle / "manifest.json").read_bytes().endswith(b"\n")
    assert b"\r" not in (bundle / "manifest.json").read_bytes()
    assert str(bundle) not in (bundle / "manifest.json").read_text(encoding="utf-8")


def test_export_llms_is_generated_from_agents_and_all_entries(
    tmp_path: Path,
) -> None:
    repo = _prepared_repo(tmp_path)
    assert run_atlas("export", cwd=repo).returncode == 0

    bundle = repo / BUNDLE
    agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    llms = (bundle / "llms.txt").read_text(encoding="utf-8")
    graph = _graph(repo)

    assert llms.startswith("# Atlas Bundle\n")
    assert "## Lean AGENTS" in llms
    assert agents.strip() in llms
    assert "atlas-bundle/manifest.json" in llms
    assert "## Entries" in llms
    for entry in graph["entries"]:
        assert f"`{entry['name']}`" in llms
        if entry["target"]:
            assert entry["target"] in llms
        assert f"{entry['path']}:{entry['line']}" in llms


def test_export_viewer_is_single_file_offline_and_renders_topology(
    tmp_path: Path,
) -> None:
    repo = _prepared_repo(tmp_path)
    assert run_atlas("export", cwd=repo).returncode == 0

    viewer = (repo / BUNDLE / "viewer" / "index.html").read_text(encoding="utf-8")
    assert viewer.startswith("<!DOCTYPE html>\n")
    assert "Atlas Bundle" in viewer
    assert "Repository topology" in viewer
    assert "app.py" in viewer
    assert "util.py" in viewer
    assert "Entries" in viewer
    assert "Bundle contents" in viewer
    assert "manifest.json" in viewer
    assert "CODEMAP.md" in viewer
    assert "source_sha" in viewer.lower() or "Source SHA" in viewer
    assert "graph_hash" in viewer.lower() or "Graph hash" in viewer

    assert "<script" not in viewer.lower()
    assert "src=" not in viewer.lower()
    assert "href=" not in viewer.lower()
    assert "http://" not in viewer.lower()
    assert "https://" not in viewer.lower()
    assert str(repo) not in viewer


def test_export_is_deterministic_replaces_stale_files_and_stays_hygienic(
    tmp_path: Path,
) -> None:
    repo = _prepared_repo(tmp_path)
    assert run_atlas("export", cwd=repo).returncode == 0
    bundle = repo / BUNDLE
    before = _bundle_files(bundle)
    stale = bundle / "stale.txt"
    stale.write_text("remove me\n", encoding="utf-8")

    second = run_atlas("export", cwd=repo)

    assert second.returncode == 0, second.stderr
    after = _bundle_files(bundle)
    assert "stale.txt" not in after
    assert before == after
    for relative, payload in after.items():
        assert b"\r" not in payload, relative
        assert str(repo).encode("utf-8") not in payload, relative
        if relative.endswith((".md", ".txt", ".html", ".json")):
            text = payload.decode("utf-8")
            assert TIMESTAMP.search(text) is None, relative


def test_export_does_not_modify_graph_or_codemap(tmp_path: Path) -> None:
    repo = _prepared_repo(tmp_path)
    before = {
        relative: (repo / relative).read_bytes()
        for relative in (".atlas/graph.json", "CODEMAP.md")
    }

    assert run_atlas("export", cwd=repo).returncode == 0

    after = {
        relative: (repo / relative).read_bytes()
        for relative in (".atlas/graph.json", "CODEMAP.md")
    }
    assert after == before


def test_export_requires_build_and_agents_and_fails_cleanly(
    tmp_path: Path,
) -> None:
    repo = copy_fixture(tmp_path, "python_repo")

    missing_build = run_atlas("export", cwd=repo)
    assert missing_build.returncode == 1
    assert missing_build.stdout == ""
    assert ".atlas/graph.json" in missing_build.stderr
    assert "atlas build" in missing_build.stderr
    assert "Traceback" not in missing_build.stderr
    assert not (repo / BUNDLE).exists()

    assert run_atlas("build", cwd=repo).returncode == 0
    missing_agents = run_atlas("export", cwd=repo)
    assert missing_agents.returncode == 1
    assert "AGENTS.md" in missing_agents.stderr
    assert "Traceback" not in missing_agents.stderr
    assert not (repo / BUNDLE).exists()

    (repo / "AGENTS.md").write_text("# Instructions\n", encoding="utf-8")
    (repo / "CODEMAP.md").unlink()
    missing_codemap = run_atlas("export", cwd=repo)
    assert missing_codemap.returncode == 1
    assert "CODEMAP.md" in missing_codemap.stderr
    assert "Traceback" not in missing_codemap.stderr
    assert not (repo / BUNDLE).exists()


def test_export_copies_skill_tree_and_skips_symlinks(tmp_path: Path) -> None:
    repo = _prepared_repo(tmp_path)
    extra = repo / "skills" / "extra"
    extra.mkdir()
    (extra / "SKILL.md").write_text(
        "Trigger: when extra detail is needed\n\n# Extra\n\nKeep this detail.\n",
        encoding="utf-8",
    )
    (extra / "notes.txt").write_bytes(b"detail without a trailing newline")
    outside = tmp_path / "outside.txt"
    outside.write_text("must not be copied\n", encoding="utf-8")
    try:
        (extra / "escape.txt").symlink_to(outside)
        has_symlink = True
    except OSError:
        has_symlink = False

    assert run_atlas("export", cwd=repo).returncode == 0

    bundle = repo / BUNDLE
    assert (bundle / "skills" / "extra" / "SKILL.md").is_file()
    assert (bundle / "skills" / "extra" / "notes.txt").read_bytes() == (
        b"detail without a trailing newline"
    )
    if has_symlink:
        assert not (bundle / "skills" / "extra" / "escape.txt").exists()
