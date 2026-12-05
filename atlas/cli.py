"""Atlas command line interface.

`build`, `serve`, `check`, `slim`, and `export` are implemented behind one
versioned entry point.  Each command keeps its own clean failure behaviour so
the CLI contract is stable for tests and CI.
"""

from __future__ import annotations

import argparse
from typing import NamedTuple

from atlas import __version__
from atlas.slim import DEFAULT_MAX_COST_USD


class Command(NamedTuple):
    """One Atlas command: help text plus the ticket that implements it."""

    name: str
    description: str
    ticket: int


# Ordered exactly as `atlas --help` must list them.
COMMANDS: tuple[Command, ...] = (
    Command(
        "build",
        "Build the Code Graph and render CODEMAP.md (offline, deterministic).",
        3,
    ),
    Command(
        "serve",
        "Start the read-only Serve MCP server over stdio for Code Graph "
        "navigation queries.",
        4,
    ),
    Command(
        "check",
        "Run the Check validator over CODEMAP paths, signatures, triggers, "
        "and Drift.",
        5,
    ),
    Command(
        "slim",
        "Relocate detail into Triggered Skills to hold the Lean AGENTS budget.",
        7,
    ),
    Command(
        "export",
        "Assemble the OKF Bundle directory with llms.txt and Viewer.",
        8,
    ),
)

DESCRIPTION = "Atlas: deterministic Code Graph, CODEMAP, and read-only MCP Serve."


def _formatter(prog: str) -> argparse.HelpFormatter:
    # Fixed width keeps help output identical on every terminal and in Docker.
    return argparse.HelpFormatter(prog, width=120)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atlas",
        description=DESCRIPTION,
        formatter_class=_formatter,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"atlas {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")
    for command in COMMANDS:
        subparser = subparsers.add_parser(
            command.name,
            help=command.description,
            description=command.description,
            formatter_class=_formatter,
        )
        if command.name in ("build", "serve", "check", "slim", "export"):
            subparser.add_argument(
                "path",
                nargs="?",
                default=".",
                help="repository root directory (default: .)",
            )
        if command.name == "slim":
            subparser.add_argument(
                "--input",
                "--source",
                dest="input",
                default="AGENTS.md",
                help="root instruction file, relative to the repository (default: AGENTS.md)",
            )
            subparser.add_argument(
                "--no-llm",
                action="store_true",
                help=(
                    "force the deterministic heuristic path; no API keys or "
                    "network required"
                ),
            )
            subparser.add_argument(
                "--max-cost",
                type=float,
                default=DEFAULT_MAX_COST_USD,
                metavar="USD",
                help=(
                    "abort before any LLM call when the estimated cost exceeds "
                    f"this cap (default: {DEFAULT_MAX_COST_USD:.2f})"
                ),
            )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "build":
        from atlas.build import run_build

        return run_build(args.path)

    if args.command == "serve":
        from atlas.serve import run_serve

        return run_serve(args.path)

    if args.command == "check":
        from atlas.check import run_check

        return run_check(args.path)

    if args.command == "slim":
        from atlas.slim import run_slim

        return run_slim(
            args.path,
            input_path=args.input,
            no_llm=args.no_llm,
            max_cost_usd=args.max_cost,
        )

    if args.command == "export":
        from atlas.export import run_export

        return run_export(args.path)

    parser.error(f"unknown command: {args.command}")
    return 2
