"""Localhost Atlas Dashboard & Workbench (`atlas-ui`)."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from atlas import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atlas-ui",
        description="Start the local offline Atlas Dashboard & Workbench.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="repository root directory (default: .)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind address (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8420,
        help="port to listen on (default: 8420)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="do not open a browser tab automatically",
    )
    parser.add_argument(
        "--no-build",
        action="store_true",
        help="skip automatic atlas build on startup",
    )
    parser.add_argument(
        "--log-level",
        default="info",
        choices=("critical", "error", "warning", "info", "debug", "trace"),
        help="server log level (default: info)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"atlas-ui {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    root = Path(args.path)
    if not root.exists():
        print(f"atlas-ui: root not found: {args.path}", file=sys.stderr)
        return 1
    if not root.is_dir():
        print(f"atlas-ui: root is not a directory: {args.path}", file=sys.stderr)
        return 1

    try:
        import uvicorn
    except ImportError:
        print(
            "atlas-ui: UI dependencies are not installed; run `pip install -e .[ui]`",
            file=sys.stderr,
        )
        return 1

    from atlas.build import run_build
    from atlas.ui.app import create_app

    resolved = root.resolve()
    if not args.no_build:
        print(f"atlas-ui: running atlas build for {resolved.name}...", flush=True)
        build_code = run_build(str(resolved))
        sys.stdout.flush()
        sys.stderr.flush()
        if build_code != 0:
            print(
                f"atlas-ui: warning: initial atlas build exited with code {build_code}; "
                "starting UI anyway",
                file=sys.stderr,
                flush=True,
            )

    app = create_app(resolved)
    url = f"http://{args.host}:{args.port}"
    print(f"atlas-ui: serving {resolved.name} at {url}", flush=True)

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0
