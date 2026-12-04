"""Shared black-box helpers for the Atlas test seam (the `atlas` CLI)."""

from __future__ import annotations

import pytest

from tests.support import run_atlas


@pytest.fixture(name="atlas")
def atlas_fixture():
    """Run the Atlas CLI as a user would: `python -m atlas ...`."""

    return run_atlas
