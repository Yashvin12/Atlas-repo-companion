"""Behaviour tests for the Atlas CLI contract."""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from tests.support import EXPECTED_COMMANDS, EXPECTED_VERSION, ROOT, STUB_TICKETS

COMMAND_LINE = re.compile(r"^\s{2,}(?P<name>[a-z]+)\s{2,}(?P<description>\S.*)$")


def _command_help(stdout: str) -> dict[str, str]:
    commands = {}
    for line in stdout.splitlines():
        match = COMMAND_LINE.match(line)
        if match:
            commands[match.group("name")] = match.group("description").strip()
    return commands


def test_version_prints_single_line(atlas):
    result = atlas("--version")

    assert result.returncode == 0
    assert result.stdout == f"atlas {EXPECTED_VERSION}\n"
    assert result.stderr == ""


def test_help_lists_exactly_the_five_commands_with_glossary_descriptions(atlas):
    result = atlas("--help")

    assert result.returncode == 0
    assert result.stderr == ""
    assert _command_help(result.stdout) == EXPECTED_COMMANDS
    assert "{build,serve,check,slim,export}" in result.stdout


def test_no_arguments_prints_help_and_exits_zero(atlas):
    result = atlas()

    assert result.returncode == 0
    assert result.stderr == ""
    assert "usage: atlas" in result.stdout
    assert _command_help(result.stdout) == EXPECTED_COMMANDS


@pytest.mark.parametrize(("command", "ticket"), sorted(STUB_TICKETS.items()))
def test_unimplemented_command_is_a_clean_not_implemented_diagnostic(
    atlas, command, ticket
):
    result = atlas(command)

    assert result.returncode == 3
    assert result.stdout == ""
    assert "Traceback" not in result.stderr

    lines = [line for line in result.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, result.stderr
    diagnostic = lines[0]
    assert "not implemented" in diagnostic.lower()
    assert f"#{ticket}" in diagnostic
    assert command in diagnostic


def test_unimplemented_commands_share_the_same_exit_code(atlas):
    exit_codes = {atlas(command).returncode for command in STUB_TICKETS}

    assert exit_codes == {3}


def test_build_help_documents_the_optional_path(atlas):
    result = atlas("build", "--help")

    assert result.returncode == 0
    assert result.stderr == ""
    assert "path" in result.stdout
    assert "Build the Code Graph" in result.stdout


DOCKER = shutil.which("docker")
DOCKER_E2E = DOCKER is not None and os.environ.get("ATLAS_TEST_DOCKER") == "1"


@pytest.mark.skipif(
    not DOCKER_E2E,
    reason="Docker end-to-end test is opt-in (requires docker + ATLAS_TEST_DOCKER=1)",
)
def test_docker_image_matches_local_version_and_help(atlas):
    image = "atlas-under-test:local"

    subprocess.run(
        [DOCKER, "build", "-t", image, "."],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    def docker(*args: str) -> str:
        return subprocess.run(
            [DOCKER, "run", "--rm", image, *args],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout

    assert (
        docker("--version")
        == atlas("--version").stdout
        == f"atlas {EXPECTED_VERSION}\n"
    )
    assert docker("--help") == atlas("--help").stdout
