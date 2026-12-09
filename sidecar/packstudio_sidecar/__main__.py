"""Entry point for `python -m packstudio_sidecar`."""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .server import serve_stdio


def main(argv: list[str] | None = None) -> int:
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
