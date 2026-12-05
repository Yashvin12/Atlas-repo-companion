"""Shared black-box helpers for the Atlas test seam (the `atlas` CLI)."""

from __future__ import annotations

import pytest

from tests.support import run_atlas

LLM_ENV_KEYS = (
    "ANTHROPIC_API_KEY",
    "ATLAS_SLIM_MODEL",
    "ATLAS_SLIM_BASE_URL",
)


@pytest.fixture(autouse=True)
def _keep_tests_offline(monkeypatch):
    """Keep the optional Slim provider from making live calls in tests."""

    for key in LLM_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(name="atlas")
def atlas_fixture():
    """Run the Atlas CLI as a user would: `python -m atlas ...`."""

    return run_atlas
