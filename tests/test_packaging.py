"""Packaging guards: the single Atlas version line must not drift.

These tests read the checked-in configuration rather than importing internals,
except where the installed console script itself is under test.
"""

from __future__ import annotations

import re
import tomllib
from importlib import metadata

import atlas.cli

from tests.support import EXPECTED_VERSION, ROOT

GRAMMARS = {
    "tree-sitter": ("0.27.0", "v0.27.0", "6070dbfefd326bd735e5683eb128cc1b57dad0c0"),
    "tree-sitter-python": (
        "0.25.0",
        "v0.25.0",
        "293fdc02038ee2bf0e2e206711b69c90ac0d413f",
    ),
    "tree-sitter-typescript": (
        "0.23.2",
        "v0.23.2",
        "f975a621f4e7f532fe322e13c4f79495e0a7b2e7",
    ),
}

EXPECTED_BASE_IMAGE_DIGEST = (
    "168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7"
)


def _package_version() -> str:
    init = (ROOT / "atlas" / "__init__.py").read_text(encoding="utf-8")
    assignments = re.findall(r'^__version__\s*=\s*"([^"]+)"\s*$', init, re.MULTILINE)
    assert len(assignments) == 1, "atlas/__init__.py must hold one version source"
    assert init.count("__version__") == 1
    return assignments[0]


def _grammars_lock() -> dict[str, tuple[str, str, str]]:
    rows: dict[str, tuple[str, str, str]] = {}
    for line in (ROOT / "grammars.lock").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        package, version, tag, commit = line.split()
        rows[package] = (version, tag, commit)
    return rows


def _grammar_arg_names() -> list[str]:
    return [f"{package.upper().replace('-', '_')}_SHA" for package in GRAMMARS]


def _dockerfile() -> str:
    return (ROOT / "Dockerfile").read_text(encoding="utf-8")


def _logical_dockerfile() -> str:
    # Join backslash-continued lines so a RUN block reads as one instruction.
    return _dockerfile().replace("\\\n", " ")


def _docker_args() -> dict[str, str]:
    args = {}
    for match in re.finditer(
        r"^ARG\s+([A-Z0-9_]+)=(\S+)\s*$", _dockerfile(), re.MULTILINE
    ):
        args[match.group(1)] = match.group(2)
    return args


def test_package_exposes_one_version_source():
    assert _package_version() == EXPECTED_VERSION


def test_pyproject_declares_the_single_version_package():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]

    assert project["name"] == "atlas"
    assert project["dynamic"] == ["version"]
    assert project["requires-python"] == ">=3.13,<3.14"
    assert project["scripts"]["atlas"] == "atlas.cli:main"
    assert pyproject["tool"]["hatch"]["version"]["path"] == "atlas/__init__.py"

    runtime = {dep.split("==")[0]: dep for dep in project["dependencies"]}
    for package, (version, _, _) in GRAMMARS.items():
        assert runtime[package] == f"{package}=={version}"

    assert "pytest==9.2.0" in pyproject["dependency-groups"]["dev"]


def test_console_script_resolves_to_cli_main():
    scripts = [
        entry_point
        for entry_point in metadata.entry_points(group="console_scripts")
        if entry_point.name == "atlas"
    ]

    assert len(scripts) == 1, "exactly one `atlas` console script must be declared"
    entry_point = scripts[0]
    assert entry_point.value == "atlas.cli:main"

    loaded = entry_point.load()
    assert callable(loaded)
    assert loaded is atlas.cli.main


def test_grammars_lock_records_sorted_upstream_provenance():
    rows = _grammars_lock()

    assert rows == GRAMMARS
    assert list(rows) == sorted(rows)
    assert not re.search(r"\b\d{4}-\d{2}-\d{2}\b", (ROOT / "grammars.lock").read_text())


def test_grammars_lock_matches_package_pins():
    rows = _grammars_lock()
    for package, (version, _, _) in rows.items():
        dependency = f"{package}=={version}"
        assert dependency in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_dockerfile_pins_base_image_by_digest():
    match = re.search(
        r"^FROM\s+python:3\.13-slim@sha256:([0-9a-f]{64})\s*$",
        _dockerfile(),
        re.MULTILINE,
    )

    assert match is not None
    assert match.group(1) == EXPECTED_BASE_IMAGE_DIGEST


def test_dockerfile_version_arg_matches_package():
    assert _docker_args()["ATLAS_VERSION"] == _package_version() == EXPECTED_VERSION


def test_dockerfile_grammar_args_match_grammars_lock():
    args = _docker_args()
    rows = _grammars_lock()

    for package, (_, _, commit) in rows.items():
        arg_name = f"{package.upper().replace('-', '_')}_SHA"
        assert args[arg_name] == commit


def test_dockerfile_only_installs_hash_pinned_requirements():
    logical = _logical_dockerfile()

    pip_lines = [line for line in logical.splitlines() if "pip install" in line]
    assert pip_lines, "Dockerfile must install dependencies"
    for line in pip_lines:
        assert "--require-hashes" in line
        assert "requirements.lock" in line

    assert "apt-get" not in logical
    assert "apt install" not in logical
    assert "pip install tree-sitter" not in logical


def test_dockerfile_entrypoint_labels_and_version_gate():
    dockerfile = _dockerfile()
    args = _docker_args()

    assert 'ENTRYPOINT ["atlas"]' in dockerfile
    assert 'CMD ["--help"]' in dockerfile
    assert "PYTHONPATH=/app" in dockerfile
    assert "atlas --version" in dockerfile
    assert "atlas --help" in dockerfile
    assert "${ATLAS_VERSION}" in dockerfile

    assert 'org.opencontainers.image.version="${ATLAS_VERSION}"' in dockerfile
    for name in _grammar_arg_names():
        assert args[name]
        assert '${' + name + '}' in dockerfile
    assert "org.opencontainers.image.title" in dockerfile


def test_requirements_lock_hashes_every_grammar_package():
    requirements = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    normalized = requirements.replace("\\\n", "\n")

    for package, (version, _, _) in GRAMMARS.items():
        pattern = (
            rf"^{re.escape(package)}=={re.escape(version)}\s*\n"
            rf"(?:\s*--hash=sha256:[0-9a-f]{{64}}\s*\n)+"
        )
        assert re.search(pattern, normalized, re.MULTILINE), (
            f"{package}=={version} needs at least one sha256 hash"
        )


def test_dockerignore_excludes_local_build_artifacts():
    entries = {
        line.strip()
        for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }

    assert {".git", ".venv", "__pycache__", ".pytest_cache", "tests"} <= entries


def test_gitignore_covers_local_build_artifacts():
    entries = {
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }

    assert {
        ".venv/",
        "__pycache__/",
        ".pytest_cache/",
        "*.egg-info/",
        "dist/",
        "build/",
    } <= entries
