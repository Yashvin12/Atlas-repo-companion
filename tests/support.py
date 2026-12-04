"""Shared constants and CLI runner for the Atlas black-box test seam."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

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

STUB_TICKETS = {"build": 3, "serve": 4, "check": 5, "slim": 7, "export": 8}


def run_atlas(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the Atlas CLI as a user would: `python -m atlas ...`."""

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "atlas", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )
