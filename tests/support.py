"""Shared constants and CLI runner for the Atlas black-box test seam."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"

EXPECTED_VERSION = "0.1.0"

# Ordered exactly as `atlas --help` must list them.
EXPECTED_COMMANDS = {
    "build": "Build the Code Graph and render CODEMAP.md (offline, deterministic).",
    "serve": (
        "Start the read-only Serve MCP server over stdio for Code Graph "
        "navigation queries."
    ),
    "check": (
        "Run the Check validator over CODEMAP paths, signatures, triggers, "
        "and Drift."
    ),
    "slim": "Relocate detail into Triggered Skills to hold the Lean AGENTS budget.",
    "export": "Assemble the OKF Bundle directory with llms.txt and Viewer.",
}

STUB_TICKETS = {"check": 5, "slim": 7, "export": 8}


def _run_cli(
    *args: str,
    cwd: Path | None = None,
    input: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `python -m atlas ...` with the repo importable."""

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "atlas", *args],
        cwd=cwd or ROOT,
        input=input,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def run_atlas(
    *args: str, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the Atlas CLI as a user would: `python -m atlas ...`."""

    return _run_cli(*args, cwd=cwd)


def _jsonrpc_line(request: str | dict) -> str:
    if isinstance(request, str):
        return request
    return json.dumps(request, separators=(",", ":"), ensure_ascii=False)


def run_serve_session(
    requests: list[str | dict],
    cwd: Path,
    *args: str,
) -> subprocess.CompletedProcess[str]:
    """Feed newline-delimited JSON-RPC requests to `atlas serve` and close stdin."""

    payload = "".join(f"{_jsonrpc_line(request)}\n" for request in requests)
    return _run_cli("serve", *args, cwd=cwd, input=payload)


def copy_fixture(tmp_path: Path, name: str) -> Path:
    """Copy a committed fixture repo so a build never writes into the repo."""

    destination = tmp_path / name
    shutil.copytree(FIXTURES / name, destination)
    return destination
