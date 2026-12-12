"""Entry point for `python -m packstudio_sidecar`."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .server import serve_stdio


def _ensure_utf8_stdio() -> None:
    """Force UTF-8 stdin/stdout/stderr so Windows codepages never corrupt Chinese JSON-RPC."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        prog="packstudio-sidecar",
        description="PackStudio Python geometry computation sidecar",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print sidecar version and exit.",
    )
    args = parser.parse_args(argv)

    if args.version:
        print(__version__)
        return 0

    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
