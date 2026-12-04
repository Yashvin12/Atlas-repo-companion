"""Shared black-box helpers for the Atlas test seam (the `atlas` CLI)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _run(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "atlas", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


@pytest.fixture(name="atlas")
def atlas_fixture():
    """Run the Atlas CLI as a user would: `python -m atlas ...`."""

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return _run(*args)

    return run
