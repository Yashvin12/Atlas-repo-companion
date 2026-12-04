"""Atlas command line interface.

Only the command skeleton lives here for now. Each command is a stub that
reports the ticket that will implement it, so the CLI contract (version, help
and failure behaviour) can be relied on before the features land.
"""

from __future__ import annotations

import argparse
import sys

from atlas import __version__

# Ordered exactly as `atlas --help` must list them.
COMMANDS: dict[str, str] = {
    "build": "Build the Code Graph and render CODEMAP.md (offline, deterministic).",
    "serve": "Serve the Code Graph read-only over MCP stdio for navigation queries.",
    "check": "Check CODEMAP paths, signatures, triggers, and Drift; fail CI on hard errors.",
    "slim": "Relocate detail into Triggered Skills to hold the Lean AGENTS budget.",
    "export": "Assemble the OKF Bundle directory with llms.txt and Viewer.",
}

# Ticket that turns each stub into a real command.
OWNING_TICKETS: dict[str, int] = {
    "build": 3,
    "serve": 4,
    "check": 5,
    "slim": 7,
    "export": 8,
}

DESCRIPTION = (
    "Agent-ready repo companion: offline determinism, a checked-in Code Graph, "
    "a CODEMAP, and a read-only MCP Serve."
)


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
    for name, description in COMMANDS.items():
        subparsers.add_parser(
            name,
            help=description,
            description=description,
            formatter_class=_formatter,
        )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    ticket = OWNING_TICKETS[args.command]
    print(
        f"atlas {args.command}: not implemented yet (owned by ticket #{ticket})",
        file=sys.stderr,
    )
    return 3
